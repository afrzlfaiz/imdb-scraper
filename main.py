import argparse
import asyncio
import csv
import json
import os
import re
from datetime import datetime
from urllib.parse import urlencode, urlparse

import requests
from dotenv import load_dotenv
from playwright.async_api import async_playwright
from rich.console import Console
from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn
from rich.prompt import Prompt
from rich.text import Text

console = Console()

load_dotenv()

COOKIE_STRING = os.getenv("IMDB_COOKIE_STRING", "")
PERSISTED_QUERY_HASH = "286aee4ac14648e42c02c576e0cd29c33e9113f022290145cb1872968b389505"
GRAPHQL_URL = "https://caching.graphql.imdb.com/"
DEFAULT_MAX_REVIEWS = 100
PAGE_SIZE = 25


def parse_cookie_string(cookie_string):
    cookies = []
    for item in cookie_string.split(';'):
        item = item.strip()
        if '=' in item:
            name, value = item.split('=', 1)
            if value.startswith('"') and value.endswith('"'):
                value = value[1:-1]
            cookies.append({
                'name': name,
                'value': value,
                'domain': '.imdb.com',
                'path': '/'
            })
    return cookies


def parse_reviews_from_payload(data):
    title = data.get('data', {}).get('title', {})
    reviews = title.get('reviews', {})
    page_info = reviews.get('pageInfo', {})
    edges = reviews.get('edges', [])

    parsed = []
    for edge in edges:
        node = edge.get('node', {})
        author = node.get('author', {})
        helpfulness = node.get('helpfulness', {})
        summary = node.get('summary', {})
        text_obj = node.get('text', {}).get('originalText', {})

        parsed.append({
            'review_id': node.get('id'),
            'username': author.get('username', {}).get('text'),
            'user_id': author.get('userId'),
            'summary': summary.get('originalText'),
            'rating': node.get('authorRating'),
            'date': node.get('submissionDate'),
            'up_votes': helpfulness.get('upVotes'),
            'down_votes': helpfulness.get('downVotes'),
            'spoiler': node.get('spoiler'),
            'review_html': text_obj.get('plaidHtml'),
        })

    return parsed, page_info


def dedupe_reviews(rows):
    unique = {}
    for row in rows:
        review_id = row.get('review_id')
        if review_id and review_id not in unique:
            unique[review_id] = row
    return list(unique.values())


def save_reviews_to_csv(rows, tconst):
    if not rows:
        return None

    filename = f"imdb_reviews_{tconst}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    fieldnames = [
        'review_id', 'username', 'user_id', 'summary', 'rating', 'date',
        'up_votes', 'down_votes', 'spoiler', 'review_html'
    ]

    with open(filename, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    return filename


def build_graphql_url(tconst, end_cursor):
    variables = {
        "after": end_cursor,
        "const": tconst,
        "filter": {},
        "first": PAGE_SIZE,
        "locale": "en-US",
        "sort": {"by": "HELPFULNESS_SCORE", "order": "DESC"},
    }
    extensions = {
        "persistedQuery": {
            "sha256Hash": PERSISTED_QUERY_HASH,
            "version": 1,
        }
    }
    params = {
        "operationName": "TitleReviewsRefine",
        "variables": json.dumps(variables, separators=(",", ":")),
        "extensions": json.dumps(extensions, separators=(",", ":")),
    }
    return f"{GRAPHQL_URL}?{urlencode(params)}"


def fetch_reviews_page(session, tconst, end_cursor):
    url = build_graphql_url(tconst, end_cursor)
    response = session.get(
        url,
        headers={"content-type": "application/json"},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def extract_from_next_data(next_data):
    content_data = next_data.get('props', {}).get('pageProps', {}).get('contentData', {})
    return parse_reviews_from_payload(content_data)


def extract_tconst_from_url(movie_url):
    parsed = urlparse(movie_url)
    match = re.search(r"/title/(tt\d+)/", parsed.path)
    if not match:
        raise ValueError("Invalid IMDb title URL. Example: https://www.imdb.com/title/tt0068646/")
    return match.group(1)


async def get_first_page_data(tconst):
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1366, "height": 768},
            locale="en-US",
            timezone_id="Asia/Jakarta",
            extra_http_headers={
                "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
                "Referer": "https://www.imdb.com/",
                "DNT": "1",
            },
        )

        cookies = parse_cookie_string(COOKIE_STRING)
        if cookies:
            await context.add_cookies(cookies)

        page = await context.new_page()
        await page.goto(f'https://www.imdb.com/title/{tconst}/reviews/', wait_until='networkidle')
        await asyncio.sleep(3)

        next_data = await page.evaluate('''
            () => {
                const script = document.querySelector('#__NEXT_DATA__');
                if (script) return JSON.parse(script.textContent);
                return null;
            }
        ''')

        await browser.close()

        if not next_data:
            return [], {}, None, None

        first_rows, first_page_info = extract_from_next_data(next_data)
        end_cursor = first_page_info.get('endCursor')
        return first_rows, first_page_info, end_cursor, None


def collect_reviews_requests(tconst, first_rows, first_page_info, limit, progress, task_id):
    session = requests.Session()
    for cookie in parse_cookie_string(COOKIE_STRING):
        session.cookies.set(cookie['name'], cookie['value'], domain='.imdb.com', path='/')

    all_rows = dedupe_reviews(first_rows)
    page_info = first_page_info or {}
    end_cursor = page_info.get('endCursor')
    has_next = bool(page_info.get('hasNextPage'))

    page_number = 1
    progress.update(
        task_id,
        description=f"Fetching page {page_number}",
        completed=min(len(all_rows), limit),
    )

    while has_next and end_cursor and len(all_rows) < limit:
        page_number += 1
        payload = fetch_reviews_page(session, tconst, end_cursor)
        rows, page_info = parse_reviews_from_payload(payload)
        all_rows.extend(rows)
        all_rows = dedupe_reviews(all_rows)
        end_cursor = page_info.get('endCursor')
        has_next = bool(page_info.get('hasNextPage'))
        progress.update(
            task_id,
            description=f"Fetching page {page_number}",
            completed=min(len(all_rows), limit),
        )

    return all_rows[:limit], end_cursor


def parse_args():
    parser = argparse.ArgumentParser(description="IMDb review collector")
    parser.add_argument("--url", help="IMDb title URL, example: https://www.imdb.com/title/tt0068646/")
    parser.add_argument("--limit", type=int, help="Number of reviews to fetch")
    return parser.parse_args()


def get_input_or_prompt(args):
    if args.url:
        movie_url = args.url.strip()
    else:
        movie_url = Prompt.ask(
            Text("Enter IMDb title URL", style="bold cyan"),
        ).strip()

    if args.limit is not None:
        limit = args.limit
    else:
        raw_limit = Prompt.ask(
            Text("Number of reviews", style="bold cyan"),
            default=str(DEFAULT_MAX_REVIEWS),
        ).strip()
        limit = int(raw_limit) if raw_limit else DEFAULT_MAX_REVIEWS

    if limit <= 0:
        raise ValueError("Limit must be > 0")

    return movie_url, limit


async def main():
    if not COOKIE_STRING.strip():
        console.print("[bold red][-][/bold red] IMDB_COOKIE_STRING is empty")
        return

    args = parse_args()

    try:
        movie_url, limit = get_input_or_prompt(args)
        tconst = extract_tconst_from_url(movie_url)
    except Exception as e:
        console.print(f"[bold red][-][/bold red] {e}")
        return

    progress = Progress(
        TextColumn("[bold cyan]{task.description}"),
        BarColumn(bar_width=40),
        TaskProgressColumn(),
        TextColumn("[bold yellow]{task.completed:.0f}/{task.total:.0f} review"),
        transient=True,
    )

    with progress:
        task_id = progress.add_task("Opening first page", total=limit, completed=0)
        first_rows, first_page_info, first_cursor, _ = await get_first_page_data(tconst)

        if not first_cursor and not first_rows:
            progress.stop()
            console.print("[bold red][-][/bold red] Failed to fetch first page")
            return

        progress.update(task_id, description="Fetching page 1", completed=min(len(first_rows), limit))
        all_rows, last_cursor = collect_reviews_requests(
            tconst,
            first_rows,
            first_page_info,
            limit,
            progress,
            task_id,
        )
        progress.update(task_id, description="Done", completed=min(len(all_rows), limit))

    csv_file = save_reviews_to_csv(all_rows, tconst)

    console.print(f"[bold green][+][/bold green] total_reviews: [bold]{len(all_rows)}[/bold]")
    console.print(f"[bold green][+][/bold green] endCursor: [bold]{last_cursor or first_cursor}[/bold]")
    if csv_file:
        console.print(f"[bold green][+][/bold green] csv: [bold]{csv_file}[/bold]")


if __name__ == "__main__":
    asyncio.run(main())
