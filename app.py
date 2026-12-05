from pathlib import Path
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="Relu Data Extraction Challenge Explorer",
    layout="wide",
)

st.title("Relu FTE Data Extraction Challenge - Results Explorer")
st.caption("Interactive viewer for Disney Cruise Line & IngredientsNetwork datasets")

DC_PATH = Path("disney_cruise_results.csv")
ING_PATH = Path("ingredients_network_results.csv")

tab1, tab2 = st.tabs(["Challenge 1: Disney Cruise", "Challenge 2: IngredientsNetwork"])

with tab1:
    if DC_PATH.exists():
        dc = pd.read_csv(DC_PATH)
        num_dates = pd.to_numeric(dc.get("Num Dates", 0), errors="coerce").fillna(0)
        is_hol = dc.get("Is Holiday", pd.Series(False, index=dc.index)).astype(str).str.lower().eq("true")
        pac_count = dc.apply(
            lambda r: "pacific" in " ".join(r.astype(str)).lower(), axis=1
        ).sum()
        dep_ports = dc.get("Departure Port", pd.Series("", index=dc.index)).astype(str).str.lower()
        miami_london = (dep_ports.str.contains("miami") | dep_ports.str.contains("london")).sum()

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Pacific Cruises", int(pac_count))
        c2.metric("Total Cruises", len(dc))
        c3.metric("Holiday Cruises", int(is_hol.sum()))
        c4.metric("> 2 Booking Dates", int((num_dates > 2).sum()))
        c5.metric("Miami / London Ports", int(miami_london))

        q1 = st.text_input("Filter Disney Cruises (title, ship, itinerary, port):", "")
        filtered_dc = dc
        if q1.strip():
            mask1 = dc.apply(lambda r: q1.lower() in " ".join(r.astype(str)).lower(), axis=1)
            filtered_dc = dc[mask1]

        st.dataframe(filtered_dc, use_container_width=True, height=420)
    else:
        st.warning("disney_cruise_results.csv not found in working directory.")

with tab2:
    if ING_PATH.exists():
        ing = pd.read_csv(ING_PATH)
        herbs_count = ing.apply(
            lambda r: any(k in " ".join(r.astype(str)).lower() for k in ("herb", "spice", "botanical")),
            axis=1,
        ).sum()

        c1, c2, c3 = st.columns(3)
        c1.metric("Total Supplier Rows", len(ing))
        c2.metric("Columns", ing.shape[1])
        c3.metric("Herbs / Spices / Botanicals", int(herbs_count))

        q2 = st.text_input("Filter Suppliers (company, description, categories, markets):", "")
        filtered_ing = ing
        if q2.strip():
            mask2 = ing.apply(lambda r: q2.lower() in " ".join(r.astype(str)).lower(), axis=1)
            filtered_ing = ing[mask2]

        st.dataframe(filtered_ing, use_container_width=True, height=420)
    else:
        st.warning("ingredients_network_results.csv not found in working directory.")
