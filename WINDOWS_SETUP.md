# Windows Setup

## Recommended runtime

Use Python 3.12 or 3.13.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

For SQLite, edit `.env`:

```env
DATABASE_URL=sqlite:///./ecommerce_api.db
REDIS_URL=
```

Run migrations and seed data:

```powershell
alembic upgrade head
python -m scripts.seed
```

Start the API:

```powershell
uvicorn app.main:app --reload
```

Run tests:

```powershell
pytest
```

Generate the static OpenAPI file:

```powershell
python -m scripts.export_openapi
```
