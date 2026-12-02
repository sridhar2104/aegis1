.PHONY: install backend frontend test docker

install:
	cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
	cd frontend && npm install

backend:
	cd backend && . .venv/bin/activate && uvicorn app.main:app --reload --port 8000

frontend:
	cd frontend && npm run dev

test:
	cd backend && . .venv/bin/activate && python -m pytest -q tests

docker:
	docker compose up --build

to run the backend and frontend in development mode, run the following commands:
backend:
cd "C:\Users\Sridhar D\Downloads\aegis\aegis\backend"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000

frontend:
cd "C:\Users\Sridhar D\Downloads\aegis\aegis\frontend"
npm install
npm run dev


VERCEL SITE:https://aegis1-delta.vercel.app/
