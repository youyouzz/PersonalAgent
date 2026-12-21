"""Preview or explicitly refresh the private, disposable index next to the library guide."""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core.library import (INDEX_NAME, MAX_INDEX_BYTES, LibraryError, directory, documents,
                          index_status, locate, missing, scan)


def refresh(root, guide, write):
    inv = scan(root)
    items = [item for item, _, _, _ in documents(inv, guide)]
    gaps = missing(inv)
    state = index_status(root, items)
    report = {"index": state, "documents": len(items), "missing": gaps, "written": False}
    if not write:
        return report
    if gaps:
        raise LibraryError("扫描不完整，未写入索引。请先查看只读预览的 missing")
    if state == "current":
        return report
    if state not in ("missing", "stale"):
        raise LibraryError("index.json 不可安全替换，已保留原文件")
    data = (json.dumps(directory(items), ensure_ascii=False, indent=2) + "\n").encode()
    if len(data) > MAX_INDEX_BYTES:
        raise LibraryError("索引超过大小限制，未写入")
    with tempfile.NamedTemporaryFile(dir=root, prefix=".index-", delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            if index_status(root, items) != state:
                raise LibraryError("写入前索引已变化，请重新检查")
            os.replace(temp.name, Path(root) / INDEX_NAME)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    report.update(index="current", written=True)
    return report


def main():
    cli = argparse.ArgumentParser(description="检查原库 index.json。仅在明确授权入库时加 --write 刷新。")
    cli.add_argument("--library", help="指定原库的绝对路径")
    cli.add_argument("--write", action="store_true", help="在原库内原子写入生成的索引")
    args = cli.parse_args()
    try:
        root, _, guide = locate(args.library)
        report = refresh(root, guide, args.write)
    except LibraryError as error:
        cli.error(str(error))
    except OSError:
        cli.error("读写索引失败，请检查原库权限和可用空间")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
