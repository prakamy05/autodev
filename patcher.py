from pathlib import Path

SEARCH_MARK = "<<<<<<< SEARCH"
DIV_MARK = "======="
REPLACE_MARK = ">>>>>>> REPLACE"


class PatchError(Exception):
    pass


def parse_blocks(patch_text: str) -> list[tuple[str, str]]:
    """Parse one or more SEARCH/REPLACE blocks using a strict line state machine."""
    lines = patch_text.replace("\r\n", "\n").splitlines()
    blocks: list[tuple[str, str]] = []
    state = "outside"
    search_buf: list[str] = []
    replace_buf: list[str] = []

    for line in lines:
        marker = line.strip()
        if state == "outside":
            if marker == SEARCH_MARK:
                search_buf, replace_buf = [], []
                state = "search"
        elif state == "search":
            if marker == DIV_MARK:
                state = "replace"
            else:
                search_buf.append(line)
        elif state == "replace":
            if marker == REPLACE_MARK:
                blocks.append(("\n".join(search_buf), "\n".join(replace_buf)))
                state = "outside"
            else:
                replace_buf.append(line)

    if state != "outside":
        raise PatchError("Malformed patch: unclosed SEARCH/REPLACE block.")
    if not blocks:
        raise PatchError("No valid SEARCH/REPLACE blocks found in LLM response.")
    return blocks


def _find_unique_line_span(src_lines: list[str], target_lines: list[str]) -> tuple[int, int] | None:
    """Fallback matcher ignoring trailing whitespace when exact match misses."""
    if not target_lines:
        return None
    norm_src = [ln.rstrip() for ln in src_lines]
    norm_tgt = [ln.rstrip() for ln in target_lines]
    hits = []
    tlen = len(norm_tgt)
    for i in range(len(norm_src) - tlen + 1):
        if norm_src[i : i + tlen] == norm_tgt:
            hits.append((i, i + tlen))
    if len(hits) > 1:
        raise PatchError("Ambiguous SEARCH block (matched multiple locations after whitespace normalization).")
    return hits[0] if hits else None


def apply_patch_text(original: str, patch_text: str) -> str:
    """Apply all SEARCH/REPLACE blocks atomically in memory, preserving CRLF/LF."""
    uses_crlf = "\r\n" in original
    working = original.replace("\r\n", "\n")
    blocks = parse_blocks(patch_text)

    for idx, (search_block, replace_block) in enumerate(blocks, start=1):
        if not search_block:
            raise PatchError(f"Block {idx} has an empty SEARCH section.")

        count = working.count(search_block)
        if count == 1:
            working = working.replace(search_block, replace_block, 1)
            continue
        if count > 1:
            raise PatchError(f"Block {idx} matched {count} locations; add more surrounding context lines.")

        src_lines = working.split("\n")
        tgt_lines = search_block.split("\n")
        span = _find_unique_line_span(src_lines, tgt_lines)
        if span is None:
            preview = search_block.splitlines()[0][:60]
            raise PatchError(f"Block {idx} SEARCH text not found (starts with: {preview!r}).")

        start, end = span
        rep_lines = [] if replace_block == "" else replace_block.split("\n")
        src_lines[start:end] = rep_lines
        working = "\n".join(src_lines)

    return working.replace("\n", "\r\n") if uses_crlf else working


def apply_patch_file(path: Path, patch_text: str) -> None:
    if not path.exists():
        raise PatchError(f"Cannot patch missing file: {path}")
    original = path.read_text(encoding="utf-8")
    updated = apply_patch_text(original, patch_text)
    path.write_text(updated, encoding="utf-8", newline="")
