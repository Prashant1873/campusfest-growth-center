import argparse
import sqlite3
from pathlib import Path
from zipfile import BadZipFile

import uvicorn
from openpyxl.utils.exceptions import InvalidFileException

from campusfest.app import create_app
from campusfest.db import database_path
from campusfest.importer import find_workbook, is_seeded, seed_workbook


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the CampusFest attendee replay.")
    parser.add_argument("command", nargs="?", choices=("serve", "seed"), default="serve")
    parser.add_argument("--workbook", type=Path, help="Path to the original attendee .xlsx workbook")
    parser.add_argument("--database", type=Path, default=database_path(), help="SQLite database file")
    parser.add_argument("--port", type=int, default=8000, help="Local server port")
    options = parser.parse_args()
    try:
        if options.command == "seed" or options.workbook or not is_seeded(options.database):
            source = options.workbook or find_workbook()
            report = seed_workbook(source, options.database)
            print(f"Attendee workbook ready in {options.database}", flush=True)
            for sheet, summary in report.items():
                print(f"  {sheet}: {summary['imported']:,} rows, {summary['duplicates']} duplicates", flush=True)
    except (OSError, ValueError, sqlite3.Error, BadZipFile, InvalidFileException) as error:
        parser.exit(1, f"CampusFest could not load the workbook: {error}\n")

    if options.command == "serve":
        uvicorn.run(create_app(options.database), host="127.0.0.1", port=options.port)


if __name__ == "__main__":
    main()
