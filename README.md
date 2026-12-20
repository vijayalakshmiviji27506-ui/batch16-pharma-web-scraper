`stg_scraped_drug_catalog` in PostgreSQL (idempotent: truncate + insert in one transaction).

## Setup

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy config\settings.example.ini config\settings.ini
```

Then enter your real PostgreSQL password in `config/settings.ini`.

## Run

```bash
python src\scrape_pharma_catalog.py
```

## Expected Output

```
HTML files parsed: 2 | Records loaded: 5 | Cold-chain items: 4
```

- 5 rows in `stg_scraped_drug_catalog` and in `output/scraped_drug_catalog.csv`
- 4 cold-chain items, 1 ambient
- `SKU-NEU-104` manufacturer is `UNKNOWN` (missing tag handled)

## Notes

- Settings live in `config/settings.ini` (ignored by Git); use `settings.example.ini` as the template.
- Logs go to `logs/web_scraper.log`.
- Branch: `feature/web-scraping-catalog`, merged through a Pull Request into `main`.
