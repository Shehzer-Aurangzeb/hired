"""Test env: outranks .env so no real secrets, keys or hired.db are used."""

import os

os.environ["HIRED_SECRET_KEY"] = "test-secret-key"
os.environ["HIRED_DATABASE_URL"] = "sqlite://"
os.environ["HIRED_PASSWORD_HASH"] = ""
# The local model would otherwise answer: ollama is probably running on this
# machine, and a suite that quietly spends 40s a call is a suite nobody runs.
os.environ["HIRED_OLLAMA_MODEL"] = ""
os.environ["HIRED_OLLAMA_URL"] = "http://127.0.0.1:9"
os.environ["HIRED_CLAUDE_PATH"] = "/nonexistent/claude"
