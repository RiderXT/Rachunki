"""Ekran Start: tylko najważniejsze informacje. Szczegóły są w pozostałych sekcjach."""
import altair as alt
import pandas as pd
import streamlit as st

from app import checklist, stats, subscriptions

MONTH_NAMES = ["styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec", "lipiec", "sierpień",
               "wrzesień", "październik", "listopad", "grudzień"]
SHORT = ["sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru"]
COLORS = {"Prąd": "#2a78d6", "Gaz": "#eb6834", "Woda": "#1baf7a"}


def zl(v):
    return f"{v:,.0f} zł".replace(",", " ")


def card(col, title, value, note=None):
    with col.container(border=True, height="stretch"):
        st.metric(title, value)
        st.caption(note or " ")


def _toggle(month, key, widget):
    checklist.set_paid(month, key, st.session_state[widget])


def render(bills, sav, subs_all, subs, fixed_month, savings_month, fuel_month):
    month = pd.Period(pd.Timestamp.today(), "M")
    estimates = {u: float(sav.loc[sav["utility"] == u, "per_month"].iloc[0]) for u in ("prad", "gaz", "woda")} \
        if sav is not None else {}
    rows = checklist.build(month, bills, subs_all, estimates)
    totals = checklist.totals(rows)
    overdue = checklist.unpaid_previous(month, bills, subs_all, estimates, start=checklist.tracking_start())

    if not overdue.empty:
        st.error(f"Zaległe z poprzednich miesięcy: {len(overdue)} na {zl(overdue['amount'].sum())}. "
                 "Odhacz je w sekcji „Płatności”.")
    if not bills.empty:
        waiting = bills[bills["pdf_path"].isna() & bills["source"].fillna("").str.startswith("mail-")]
        if not waiting.empty:
            st.warning(f"Faktury czekające na PDF: {', '.join(map(str, waiting['invoice_no']))}. "
                       "Wgraj w „Dodaj → Wgraj PDF”.")

    c = st.columns(4)
    card(c[0], "Do zapłaty", zl(totals["left"]), f"{MONTH_NAMES[month.month - 1]}, pozycji: {totals['n_left']}")
    card(c[1], "Odkładaj na media", zl(savings_month), "miesięcznie")
    card(c[2], "Stałe wydatki", zl(fixed_month), "media, subskrypcje, koszty roczne")
    card(c[3], "Paliwo", zl(fuel_month) if fuel_month else "brak danych", "średnio miesięcznie")

    left, right = st.columns([3, 2])
    with left.container(border=True):
        st.markdown("**Media w ostatnich 12 miesiącach**")
        monthly = stats.monthly_costs(bills) if not bills.empty else pd.DataFrame()
        monthly = monthly[(monthly.index <= (month - 1).to_timestamp())
                          & (monthly.index > (month - 13).to_timestamp())] if not monthly.empty else monthly
        data = [{"order": ts, "Miesiąc": f"{SHORT[ts.month - 1]} {ts:%y}", "Medium": stats.UTILITIES[u], "zł": v}
                for ts, r in monthly.iterrows() for u, v in r.items() if u != "paliwo"]
        if data:
            df = pd.DataFrame(data)
            st.altair_chart(alt.Chart(df).mark_bar().encode(
                x=alt.X("Miesiąc:N", sort=alt.SortField("order"), title=None, axis=alt.Axis(labelAngle=-45)),
                y=alt.Y("zł:Q", title=None),
                color=alt.Color("Medium:N", scale=alt.Scale(domain=list(COLORS), range=list(COLORS.values())),
                                legend=alt.Legend(orient="bottom", title=None)),
                tooltip=["Miesiąc", "Medium", alt.Tooltip("zł:Q", format=".0f")]).properties(height=280),
                width="stretch")
            st.caption("Pełne miesiące. Ostatnie mogą być niższe, jeśli faktury jeszcze nie przyszły.")
        else:
            st.info("Brak danych do wykresu.")

    with right.container(border=True):
        st.markdown(f"**Płatności: {MONTH_NAMES[month.month - 1]}**")
        st.progress(min(1.0, totals["paid"] / totals["total"]) if totals["total"] else 0.0,
                    text=f"Zapłacone {totals['n_paid']} z {totals['n']}")
        todo = rows[~rows["paid"].astype(bool)] if not rows.empty else rows
        if todo.empty:
            st.success("Nic nie zostało do zapłacenia." if totals["n"] else "Brak pozycji w tym miesiącu.")
        for r in todo.itertuples():
            widget = f"home_paid_{month}_{r.key}"
            st.checkbox(f"{r.name.split(' (szacunek')[0]} · {zl(r.amount)}" + (" (szacunek)" if r.estimated else ""),
                        key=widget, on_change=_toggle, args=(month, r.key, widget),
                        help=r.detail or None)

    bottom = st.columns(2)
    with bottom[0].container(border=True, height="stretch"):
        st.markdown("**Konta u dostawców**")
        found = False
        for utility, owner in (("prad", "Enea"), ("gaz", "PGNiG")):
            hist = stats.balance_history(bills, utility) if not bills.empty else pd.DataFrame()
            if not hist.empty:
                found = True
                value = float(hist.iloc[-1]["balance"])
                st.write(f"{owner}: {'nadpłata' if value >= 0 else 'zaległość'} **{zl(abs(value))}** "
                         f"(stan z {hist.iloc[-1]['date']:%d.%m.%Y})")
        if not found:
            st.caption("Brak danych o stanie konta.")
    with bottom[1].container(border=True, height="stretch"):
        st.markdown("**Najbliższe subskrypcje (30 dni)**")
        up = subscriptions.upcoming(subs, days=30)
        if up.empty:
            st.caption("Brak zaplanowanych płatności.")
        for r in up.head(5).itertuples():
            st.write(f"{r.date:%d.%m} · {r.name} · {zl(r.amount)}")
