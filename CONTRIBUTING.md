# Contributing

## Local Development

See [docs/local_deployment_guide.md](docs/local_deployment_guide.md) for the full local setup.

**Quick start:**
```bash
# 1. Bootstrap Python env
make bootstrap-backend

# 2. Configure backend
cp backend/.env.local.example backend/.env.local
# Fill in GEMINI_API_KEY in backend/.env.local

# 3. Start local stack
make local-up

# 4. Configure frontend
cp frontend/.env.example frontend/.env
# Set VITE_AUTH_MODE=local

# 5. Open http://localhost:5173
```

## Running Tests

```bash
# From the project root
python -m pytest backend/tests/ -v
```

## Code Style

This project uses [Ruff](https://docs.astral.sh/ruff/) for linting and [Black](https://black.readthedocs.io/) for formatting.

```bash
make lint   # ruff + black check
```

Fix formatting issues:
```bash
cd backend && black .
```

## Pull Requests

1. Fork the repository
2. Create a feature branch (`git checkout -b feat/my-feature`)
3. Make your changes and add tests where appropriate
4. Ensure `make lint` and `make test` pass
5. Open a pull request against `main` with a clear description of what changed and why
