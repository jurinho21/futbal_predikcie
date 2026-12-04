"""
Spätná kompatibilita: apka sa presunula do app.py.
Streamlit Cloud má ako hlavný súbor nastavené nikeliga_app.py — tento súbor len spustí app.py.
Po prepnutí hlavného súboru na app.py v nastaveniach Streamlit Cloud sa dá zmazať.
"""
import runpy
from pathlib import Path

runpy.run_path(str(Path(__file__).with_name("app.py")), run_name="__main__")
