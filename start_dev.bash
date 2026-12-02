cd web
npm run dev

cd api
uv run uvicorn api.main:app --port 8000 --reload