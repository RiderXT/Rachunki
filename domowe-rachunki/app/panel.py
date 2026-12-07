"""Uruchamia panel Streamlit z bibliotekami załadowanymi z góry, żeby pierwsze wejście nie czekało."""
import altair  # noqa: F401
import pandas  # noqa: F401
import pdfplumber  # noqa: F401
import pyarrow  # noqa: F401
from streamlit.web.cli import main

if __name__ == "__main__":
    main()
