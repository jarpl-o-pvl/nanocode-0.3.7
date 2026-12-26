"""NanoCode "terminal claw" mark: three pixel talons on a 16x16 grid.

The same mark is used everywhere in the interface:
  CLAW_GRID       - 16x16 pixel grid as text ("#" = orange pixel)
  CLAW_BLOCK_ROWS - compact 8-row art with half-block characters for the TUI
  CLAW_ASCII      - 16-row text art ("##" per pixel) for the splash screen
  CLAW_GLYPH      - one-character mark for titles and headers
"""

CLAW_GLYPH = "彡"

CLAW_ORANGE_256 = "38;5;209"  # closest xterm-256 colour to #D97757

CLAW_GRID = (
    "................",
    "................",
    ".....#...#......",
    ".....##..###....",
    "..#...##..###...",
    "..##..###..##...",
    "..##...##..###..",
    "...##..###..##..",
    "...##...##...#..",
    "...###..###.....",
    "....##...##.....",
    ".....#....#.....",
    "..........#.....",
    "................",
    "................",
    "................",
)


def claw_block_rows() -> tuple[str, ...]:
    """Return the mark as 8 rows of half-block characters (2 pixels per cell)."""
    rows: list[str] = []
    for y in range(0, len(CLAW_GRID), 2):
        top = CLAW_GRID[y]
        bottom = CLAW_GRID[y + 1] if y + 1 < len(CLAW_GRID) else "." * len(top)
        chars: list[str] = []
        for x in range(len(top)):
            t = top[x] == "#"
            b = bottom[x] == "#"
            if t and b:
                chars.append("█")
            elif t:
                chars.append("▀")
            elif b:
                chars.append("▄")
            else:
                chars.append(" ")
        rows.append("".join(chars).rstrip())
    return tuple(rows)


def claw_ascii() -> str:
    """Return the mark as text art, each pixel doubled for a square look."""
    return "\n".join(row.replace("#", "##").replace(".", "  ") for row in CLAW_GRID)


CLAW_BLOCK_ROWS = claw_block_rows()
CLAW_ASCII = claw_ascii()
