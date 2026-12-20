import streamlit as st
import pandas as pd
from datetime import datetime
from pathlib import Path

DB = Path("listings.csv")
st.set_page_config(page_title="Pokémon Deal Hunter", page_icon="🃏", layout="wide", initial_sidebar_state="collapsed")

st.markdown("""
<style>
.block-container {padding-top: 1.5rem; max-width: 1200px;}
div[data-testid="stMetric"] {background: rgba(120,120,120,.08); padding: 14px; border-radius: 12px;}
.stButton button, .stDownloadButton button {border-radius: 9px;}
.small-note {color: #777; font-size: .9rem;}
</style>
""", unsafe_allow_html=True)

def load_data():
    if DB.exists():
        try: return pd.read_csv(DB)
        except Exception: return pd.DataFrame()
    return pd.DataFrame(columns=["Added","Listing","Seller","URL","Asking (£)","Market value (£)","Target max (£)","Opening offer (£)","Condition","Status","Notes"])

def save_data(df):
    df.to_csv(DB, index=False)

df = load_data()
st.title("🃏 Pokémon Deal Hunter")
st.caption("Your Pokémon card sourcing dashboard · Target buy price: 70% of estimated market value")

with st.sidebar:
    st.header("Buying strategy")
    target_pct = st.slider("Maximum purchase price", 40, 90, 70, 1, format="%d%%")
    opening_pct = st.slider("Opening offer (% of your maximum)", 70, 100, 90, 1, format="%d%%")
    st.caption("The agent will calculate offers but will not contact sellers or purchase cards automatically.")

m1, m2, m3, m4 = st.columns(4)
m1.metric("Listings tracked", len(df))
m2.metric("Buy-zone deals", int((df["Status"] == "BUY ZONE").sum()) if len(df) else 0)
m3.metric("Needs negotiation", int((df["Status"] == "NEGOTIATE").sum()) if len(df) else 0)
potential = pd.to_numeric(df.get("Market value (£)", pd.Series(dtype=float)), errors="coerce").fillna(0).sum() if len(df) else 0
m4.metric("Tracked market value", f"£{potential:,.0f}")

st.divider()
left, right = st.columns([1.05, 1.4], gap="large")

with left:
    st.subheader("＋ Analyse a listing")
    with st.form("new_listing", clear_on_submit=True):
        title = st.text_input("Listing title", placeholder="e.g. Pokémon binder / 151 collection")
        url = st.text_input("Marketplace listing URL")
        seller = st.text_input("Seller name (optional)")
        c1, c2 = st.columns(2)
        asking = c1.number_input("Asking price (£)", min_value=0.0, step=1.0)
        market = c2.number_input("Estimated market value (£)", min_value=0.0, step=1.0)
        condition = st.selectbox("Condition", ["Unknown", "Near mint", "Excellent", "Good", "Played", "Poor / damaged", "Mixed collection"])
        notes = st.text_area("Notes / cards identified", placeholder="Set names, card numbers, condition concerns, postage...")
        photo = st.file_uploader("Listing photo (optional)", type=["jpg","jpeg","png"])
        add = st.form_submit_button("Calculate deal", type="primary", use_container_width=True)

    if add:
        ceiling = round(market * target_pct / 100, 2)
        offer = round(ceiling * opening_pct / 100, 2)
        status = "BUY ZONE" if asking <= ceiling else ("NEGOTIATE" if asking <= market else "ABOVE MARKET")
        new = {
            "Added": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "Listing": title or "Untitled listing",
            "Seller": seller,
            "URL": url,
            "Asking (£)": asking,
            "Market value (£)": market,
            "Target max (£)": ceiling,
            "Opening offer (£)": offer,
            "Condition": condition,
            "Status": status,
            "Notes": notes
        }
        df = pd.concat([df, pd.DataFrame([new])], ignore_index=True)
        save_data(df)
        st.success(f"Listing saved · {status}")
        st.metric("Your maximum buy price", f"£{ceiling:,.2f}")
        st.metric("Suggested opening offer", f"£{offer:,.2f}")
        if photo:
            st.image(photo, caption="Listing photo supplied", use_container_width=True)
        st.text_area("Suggested message — review and send yourself", value=f"Hi! Would you consider £{offer:,.2f} for this? I'm happy to arrange a straightforward collection. No worries if not.", height=95)

with right:
    st.subheader("📈 Deal pipeline")
    if len(df):
        view = df.copy()
        status_filter = st.multiselect("Filter by status", ["BUY ZONE","NEGOTIATE","ABOVE MARKET"], default=["BUY ZONE","NEGOTIATE","ABOVE MARKET"])
        view = view[view["Status"].isin(status_filter)]
        search = st.text_input("Search your tracked listings", placeholder="Search title, notes or seller")
        if search:
            mask = view.astype(str).apply(lambda col: col.str.contains(search, case=False, na=False)).any(axis=1)
            view = view[mask]
        st.dataframe(view[["Listing","Asking (£)","Market value (£)","Target max (£)","Opening offer (£)","Status","URL"]], use_container_width=True, hide_index=True)
        st.download_button("Download tracker CSV", df.to_csv(index=False).encode("utf-8"), "pokemon_deal_tracker.csv", "text/csv", use_container_width=True)
        with st.expander("Manage tracked listings"):
            choices = [f"{i}: {row['Listing']}" for i, row in df.iterrows()]
            selected = st.selectbox("Select a listing to remove", ["—"] + choices)
            if st.button("Remove selected listing", disabled=selected == "—"):
                idx = int(selected.split(":")[0])
                df = df.drop(index=idx).reset_index(drop=True)
                save_data(df)
                st.rerun()
    else:
        st.info("Your deal pipeline is empty. Add a listing to calculate its 70% buying ceiling.")
        st.markdown("**How it works**\n\n1. Add a Marketplace listing.\n2. Enter a realistic sold-price market estimate.\n3. The dashboard calculates your maximum buy price.\n4. Review the suggested opening message and contact the seller yourself.")

st.divider()
st.subheader("Roadmap")
r1, r2, r3 = st.columns(3)
r1.markdown("**1 · Card intelligence**\n\nPhoto-assisted card identification, set/card-number recognition and condition notes.")
r2.markdown("**2 · Listing discovery**\n\nMarketplace discovery through permitted access or user-submitted listing links.")
r3.markdown("**3 · Negotiation assistant**\n\nDraft replies to seller counteroffers, with a hard 70% spending ceiling.")

st.caption("MVP limitations: prices are entered manually; no live Marketplace scanning, sold-price feed, automated messaging or purchasing is connected. Verify sold comparables, authenticity, condition, postage and seller reputation before paying.")
