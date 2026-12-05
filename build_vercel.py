import shutil
from pathlib import Path


def main() -> None:
    project_root = Path(__file__).resolve().parent
    shutil.copytree(
        project_root / "static",
        project_root / "public" / "static",
        dirs_exist_ok=True,
    )


if __name__ == "__main__":
    main()
