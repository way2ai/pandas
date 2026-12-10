cd web
npm run dev

cd api
uv run uvicorn app.main:app --port 8000 --reload