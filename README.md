# IMDb Review Collector

A CLI tool to collect IMDb reviews from a title page and export them to CSV.

## Features
- Modern terminal UI with colored output (`rich`)
- Single-line dynamic progress bar from first page load through pagination
- Interactive prompts or CLI arguments
- CSV export with UTF-8 BOM (`utf-8-sig`)

## Requirements
- Python 3.9+
- Internet connection
- Valid IMDb cookie string in `.env`

## Setup

### Windows
Run:
```bat
setup.bat
```

### macOS/Linux
Run:
```bash
chmod +x setup.sh
./setup.sh
```

## Configure `.env`
The project uses:
```env
IMDB_COOKIE_STRING=...
```

Keep your current cookie value. Replace it with a new one when it is no longer valid/working.

## Start

### Windows
```bat
start.bat
```

### macOS/Linux
```bash
chmod +x start.sh
./start.sh
```

## Direct Run (optional)
```bash
python main.py
```

With arguments:
```bash
python main.py --url "https://www.imdb.com/title/tt0068646/" --limit 100
```

## Output
Generated CSV file format:
```text
imdb_reviews_<tconst>_<YYYYMMDD_HHMMSS>.csv
```

## Notes
- If a title has no reviews, the script may stop at first-page fetch.
- If your cookie expires, refresh `IMDB_COOKIE_STRING` in `.env`.
