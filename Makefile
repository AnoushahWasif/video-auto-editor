.PHONY: install lint format test test-cards

install:
	uv sync

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

test:
	uv run pytest

# renders real title cards with HyperFrames: needs Node and ffprobe, about a minute per card
test-cards:
	VIDCUT_CARD_TESTS=1 uv run pytest tests/test_cards.py
