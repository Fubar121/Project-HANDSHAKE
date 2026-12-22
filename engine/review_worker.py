"""Wait for the local runner's job-object gate before executing reviewed source."""
import pathlib
import runpy
import sys

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.stdin.buffer.readline(16) != b"RUN\n":
        sys.exit("Local review execution gate closed.")
    base = pathlib.Path(sys.argv[1]).resolve()
    entry = pathlib.Path(sys.argv[2]).resolve()
    if not entry.is_relative_to(base) or not entry.is_file():
        sys.exit("Invalid snapshot entry.")
    sys.path.insert(0, str(base))
    sys.path.insert(0, str(entry.parent))
    sys.argv = [str(entry)]
    runpy.run_path(str(entry), run_name="__main__")
