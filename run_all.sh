uv run server.py --port 8000 &
uv run geocoding_server.py --port 8001 &
uv run calculator_server.py --port 8002 &
uv run web_extract_server.py --port 8003 &
wait
