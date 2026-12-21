"""Read the live library. Only an explicit read returns original paragraphs or CSV rows."""

import argparse
import csv
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core.library import (LibraryError, csv_records, csv_rows, documents, index_status, is_document,
                          kind_of, locate, missing, normalize, read_note, scan)


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("须为正整数")
    return number


def words(values):
    result = list(dict.fromkeys(normalize(term) for term in values))
    if "" in result:
        raise LibraryError("检索词与标签不能为空")
    return result


def questions(terms, literal):
    """Split long questions into local clues without crossing common question words."""
    if literal or len(terms) != 1:
        return set()
    filler = r"以前|之前|怎么|如何|什么|哪个|应该|关于|自己|如果|我的|一下|哪些|帮我|[的了和与或]"
    generic = {"调整", "计划", "影响", "分析", "研究", "收藏", "笔记", "未来", "资料"}
    return {pair for term in terms if len(term) >= 4
            for part in re.split(filler, term)
            for pair in re.findall(r"(?=([\u3400-\u9fff]{2}))", part) if pair not in generic}


def search_rows(item, text, offset, tags):
    if item["kind"] == "csv":
        for no, cells, title, row_tags in csv_records(text):
            if not tags or any(normalize(tag) in tags for tag in row_tags):
                yield no, normalize(" ".join(cells)), normalize(title)
    else:
        for no, line in enumerate(text.splitlines()[offset:], offset + 1):
            yield no, normalize(line), ""


def match(item, text, offset, terms, tags, pairs, max_lines):
    labels = [normalize(t) for t in item["tags"]]
    if tags and not any(tag in labels for tag in tags):
        return None
    filter_rows = tags and item["kind"] == "csv"
    if filter_rows:
        labels = [t for t in labels if t in tags]
    headings = {s["line"]: normalize(s["title"]) for s in item.get("sections", [])}
    fields = {"title": [normalize(item["title"])], "tags": labels,
              "sections": list(headings.values()), "summary": [normalize(item.get("summary", ""))],
              "path": [normalize(item["path"])]}
    weights = {"title": 12, "tags": 10, "sections": 8, "summary": 6, "path": 3, "body": 1}
    hits, related = {}, {}
    for name, values in fields.items():
        for value in values:
            for term in terms:
                if term in value:
                    hits.setdefault(term, name)
            if name != "path":
                for pair in pairs:
                    if pair in value:
                        related.setdefault(pair, name)

    lines, near_lines = [], []
    if terms or filter_rows:
        for number, line, row_title in search_rows(item, text, offset, tags):
            matched = [term for term in terms if term in line]
            if matched or not terms:
                lines.append(number)
                for term in matched:
                    hits.setdefault(term, "body")
            if not hits and pairs:
                for pair in pairs:
                    if pair in row_title:
                        related[pair] = "title"
                if any(pair in line for pair in related):
                    near_lines.append(number)

    if terms and not hits and not related:
        return None
    result = {key: item[key] for key in ("path", "kind", "title", "tags")}
    result["matches"] = hits
    if related and not hits:
        result["related"] = sorted(related)
        lines = near_lines
    # Show section starts first, then other physical lines. Count hits before clipping.
    lines.sort(key=lambda no: no not in headings)
    result.update(lines=lines[:max_lines], line_count=len(lines), lines_truncated=len(lines) > max_lines)
    # An exact match always precedes any combination of approximate clues.
    score = sum(weights[field] for field in (hits or related).values())
    return (bool(hits), score, bool(lines)), result


def lookup(args, root, via, guide, inv):
    search = args.action == "search"
    hits, items, issues = [], [], []
    if search:
        terms, tags = words(args.terms), words(args.tag)
        if not terms and not tags:
            raise LibraryError("请提供检索词或 --tag 标签")
        pairs = questions(terms, args.literal)
    for entry, warnings, offset, text in documents(inv, guide):
        items.append(entry)
        if warnings:
            issues.append({"path": entry["path"], "issues": warnings})
        if search:
            result = match(entry, text, offset, terms, tags, pairs, args.max_lines)
            if result:
                hits.append(result)
    gaps = missing(inv)
    coverage = {"via": via, "guide": guide, "documents": len(items), "complete": not gaps}
    result = {"schema": "library-recall/1", "coverage": coverage, "missing": gaps,
              "metadata_issues": issues}
    if search:
        # For short keywords, partial matches are a fallback only.
        if pairs and len(terms[0]) < 6 and any(rank[0] for rank, _ in hits):
            hits = [(rank, hit) for rank, hit in hits if rank[0]]
        hits.sort(key=lambda hit: hit[0], reverse=True)
        result["items"] = [item for _, item in hits[:args.limit]]
        coverage.update(matches=len(hits), returned=len(result["items"]), truncated=len(hits) > args.limit)
    else:
        result["index"] = "incomplete" if gaps else index_status(root, items)
        result["items"] = items
    return result


def read_range(inv, guide, path, start, count):
    rel = unicodedata.normalize("NFC", path)
    if rel not in inv.files or not is_document(rel, guide):
        raise LibraryError("请使用目录中的 Markdown 或 CSV 相对路径，不跟随软链接")
    text = read_note(inv, rel)
    if text is None:
        raise LibraryError("指定文件无法读取：" + inv.skipped[rel])
    lines = text.splitlines()
    if start > len(lines):
        raise LibraryError("起始行超出文件范围")
    if count is None and kind_of(rel) == "csv":
        # Never include adjacent private records by default, even for multiline cells.
        start, end = next(((a, b) for a, b, _ in csv_rows(text) if a <= start <= b), (start, start))
    else:
        end = min(len(lines), start + (count or 30) - 1)
    return {"path": rel, "start": start, "end": end, "total_lines": len(lines),
            "has_more": end < len(lines), "lines": lines[start - 1:end]}


def main(argv=None):
    cli = argparse.ArgumentParser(description="只读检索个人知识库，实时读取本地文件，不使用缓存回答。")
    commands = cli.add_subparsers(dest="action", required=True)
    index = commands.add_parser("index", help="生成实时目录，检查本地索引是否一致，不落盘")
    search = commands.add_parser("search", help="跨标签、小节、摘要、正文和 CSV 查找候选")
    read = commands.add_parser("read", help="按相对路径和行号核对原文")
    for command in (index, search, read):
        command.add_argument("--library", help="指定库的绝对路径，优先于环境变量和默认入口")
    search.add_argument("terms", nargs="*", help="可给多个词，命中任一词即入选")
    search.add_argument("--tag", action="append", default=[], help="限指定标签，可重复，多个标签取并集")
    search.add_argument("--literal", action="store_true", help="只匹配原词，关闭长问题的近似匹配")
    search.add_argument("--limit", type=positive, default=10, help="最多返回的文件数，默认 10")
    search.add_argument("--max-lines", type=positive, default=12, help="每份文件最多列出的定位行数，默认 12")
    read.add_argument("path", help="从目录取得的库内相对路径")
    read.add_argument("--line", type=positive, default=1, help="起始行，从 1 开始")
    read.add_argument("--count", type=positive, help="读取物理行数，默认 Markdown 30 行，CSV 一条记录")
    args = cli.parse_args(argv)
    try:
        root, via, guide = locate(args.library)
        inv = scan(root)
        if args.action == "read":
            result = read_range(inv, guide, args.path, args.line, args.count)
        else:
            result = lookup(args, root, via, guide, inv)
    except LibraryError as error:
        cli.error(str(error))
    except (OSError, csv.Error):
        cli.error("读取中断，请检查文件权限或 CSV 格式")
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
