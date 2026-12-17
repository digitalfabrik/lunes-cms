# E2E Tests & User Manual Generator

E2E tests using pytest-playwright that automatically generate a user manual (Markdown + screenshots).

## Setup

```bash
# Install dependencies (pytest-playwright, mkdocs, mkdocs-material are pinned in uv.lock
# under the "e2e" extra)
uv sync --extra dev --extra e2e

# Install Playwright browser
.venv/bin/python -m playwright install chromium
```

## Running tests

```shell
# Make sure that the database is in a clean state
rm lunes_cms/db.sqlite3
./lunes_cms/lunes-cms-cli migrate
./lunes_cms/lunes-cms-cli loaddata lunes_cms/cms/fixtures/test_data.json
```

```sh
# Start the dev server first. Two settings matter for the e2e suite:
#   LUNES_CMS_DEBUG=True         — enables the file-based email backend that
#                                  test_password_reset reads emails from; without
#                                  it the SMTP backend is used and no email file
#                                  is written (test times out waiting for it).
#   LUNES_CMS_DEBUG_TOOLBAR=False — the Django Debug Toolbar overlay intercepts
#                                  pointer events and makes every click time out.
LUNES_CMS_DEBUG=True LUNES_CMS_DEBUG_TOOLBAR=False ./tools/run.sh
```

```bash
# First activate the venv
source .venv/bin/activate

# Run all tests in sequence, regenerate screenshots only for changed tests (default)
pytest e2e-tests/ -m e2e

# Against a dev server on another port, e.g. while another one occupies 8080
LUNES_CMS_E2E_BASE_URL=http://localhost:8081 pytest e2e-tests/ -m e2e

# Run all tests in sequence, regenerate screenshots
pytest e2e-tests/ -m e2e --generate=all

# With visible browser (for debugging)
pytest e2e-tests/ -m e2e --headed

# Run a single test
pytest e2e-tests/test_login.py
```

## Building the user manual

```bash
# Build HTML → user_docs_site/
mkdocs build

# Live preview at http://127.0.0.1:8000
mkdocs serve
```

## Deploy the user manual
```bash
# Run tests and deploy to GitHub Pages: https://digitalfabrik.github.io/lunes-cms/
pytest e2e-tests/ -m e2e && mkdocs gh-deploy --remote-branch gh-pages-user-docs
```

## Writing a new test

```python
import pytest
from playwright.sync_api import Page

@pytest.mark.e2e
def test_my_feature(page: Page, document, base_url: str, login) -> None:
    with document.step(
        "Open page",
        description=f"Navigate to the following URL: `{base_url}/en/admin/...`",
    ):
        page.goto(f"{base_url}/en/admin/...")

    with document.step(
        "Perform action",
        description="Description of what the user should do.",
    ):
        page.click("...")
```

Each `document.step()` block takes a screenshot after the action and writes it to `user_docs/`.

| Parameter     | Required | Description                                                      |
|---------------|----------|------------------------------------------------------------------|
| `title`       | yes      | Step heading in the generated markdown                           |
| `description` | no       | Explanatory text shown below the heading, before the screenshot  |
| `screenshot`  | no       | Set to `False` to skip the screenshot (default: `True`)          |

## Output

```
user_docs/
├── index.md
├── <testname>.md        # generated
└── screenshots/         # generated
    └── <testname>_step01.png
```
