"""Minimal markdown renderer used for work order descriptions and comments.

Supports the subset our writers use: bold, italic, inline code, links,
lists and paragraphs. HTML written by integrations is passed through so
embeds keep working (same behaviour as the legacy wiki renderer).
"""
import re


def render_markdown(text: str) -> str:
    if not text:
        return ""
    out = text.replace("\r\n", "\n")
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", out)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', out)
    paragraphs = []
    for block in out.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        lines = block.split("\n")
        if all(re.match(r"^[-*]\s+", ln) for ln in lines):
            items = "".join(f"<li>{re.sub(r'^[-*]\\s+', '', ln)}</li>" for ln in lines)
            paragraphs.append(f"<ul>{items}</ul>")
        else:
            paragraphs.append("<p>" + "<br>".join(lines) + "</p>")
    return "\n".join(paragraphs)