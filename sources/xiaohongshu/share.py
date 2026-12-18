"""Read an opened note's public share QR only, check its destination, and print the link."""

import base64
import io
import re
import sys
from urllib.parse import parse_qs, urlsplit


def checked_link(link, expected_id):
    url = urlsplit(link)
    if not (
        re.fullmatch(r"[0-9a-f]{24}", expected_id)
        and url.scheme == "https"
        and url.netloc == "www.xiaohongshu.com"
        and url.path == "/discovery/item/" + expected_id
        and not url.fragment
        and not re.search(r"[\s\\()<>]", link)
    ):
        raise ValueError("分享链接与当前笔记不符")
    query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
    if (query.get("xsec_source") != ["pc_share"] or
            set(query) - {"type", "xsec_source", "xsec_token"} or
            any(len(v) != 1 for v in query.values())):
        raise ValueError("不是预期的公开笔记分享链接")
    return link


def decode(data, note_id):
    from PIL import Image
    import zxingcpp

    prefix = "data:image/png;base64,"
    if len(data) > 300000 or not data.startswith(prefix):
        raise ValueError("仅支持小尺寸笔记分享 PNG")
    with Image.open(io.BytesIO(base64.b64decode(data[len(prefix):], validate=True)),
                    formats=["PNG"]) as image:
        if max(image.size) > 1024:
            raise ValueError("分享图片过大")
        code = zxingcpp.read_barcode(image, formats=zxingcpp.BarcodeFormat.QRCode)
        if code is None:
            raise ValueError("未识别到笔记分享码")
        return checked_link(code.text, note_id)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("请提供原帖 ID，并用标准输入传入对应的笔记分享 PNG data URL")
    try:
        print(decode(sys.stdin.read(300001).strip(), sys.argv[1]))
    except (ValueError, OSError) as exc:
        sys.exit(f"无法核对分享链接，{exc}")
