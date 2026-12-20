import streamlit as st
import pandas as pd
import requests, json, base64, re
from urllib.parse import quote_plus
from datetime import datetime
from pathlib import Path
from difflib import SequenceMatcher

DB = Path("listings.csv")
BASE_URL = "https://api.pokewallet.io"

st.set_page_config(page_title="Pokémon Deal Hunter", page_icon="🃏", layout="wide")

def load_data():
    if DB.exists():
        try:
            return pd.read_csv(DB)
        except Exception:
            pass
    return pd.DataFrame(columns=[
        "Added", "Listing", "Seller", "URL", "Asking (£)", "Market value (£)",
        "Target max (£)", "Opening offer (£)", "Condition", "Status", "Notes"
    ])

def save_data(df):
    df.to_csv(DB, index=False)

def secret(name, default=""):
    try:
        return st.secrets.get(name, default)
    except Exception:
        return default

def identify_cards(upload, key, model):
    data_url = f"data:{upload.type or 'image/jpeg'};base64,{base64.b64encode(upload.getvalue()).decode()}"
    prompt = """Identify every clearly visible Pokémon TCG card. Return ONLY JSON:
{"cards":[{"name":"card name","set_name":"set name or unknown","set_code":"printed set code if visible, otherwise unknown","card_number":"collector number exactly as printed or unknown","variant":"normal/holo/reverse holo/unknown","language":"English/Japanese/other/unknown","confidence":"high/medium/low","visual_notes":"brief notes"}]}
Do not guess unreadable details. Mark uncertain fields unknown. Do not infer authenticity or condition."""
    payload = {
        "model": model,
        "input": [{"role": "user", "content": [
            {"type": "input_text", "text": prompt},
            {"type": "input_image", "image_url": data_url, "detail": "high"}
        ]}]
    }
    response = requests.post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload, timeout=120
    )
    if not response.ok:
        raise RuntimeError(f"OpenAI API error ({response.status_code}): {response.text[:400]}")
    body = response.json()
    output = body.get("output_text", "")
    if not output:
        for item in body.get("output", []):
            for part in item.get("content", []):
                if part.get("type") == "output_text":
                    output += part.get("text", "")
    match = re.search(r"\{.*\}", output, re.S)
    if not match:
        raise RuntimeError("No readable card data returned. Try a closer, clearer photo.")
    return json.loads(match.group(0)).get("cards", [])

def poke_search(query, key, limit=50):
    response = requests.get(
        f"{BASE_URL}/search",
        params={"q": query, "limit": limit},
        headers={"X-API-Key": key},
        timeout=30
    )
    if not response.ok:
        detail = response.text[:350]
        if response.status_code == 401:
            detail = "PokéWallet rejected the API key. Check the key in Streamlit Secrets."
        elif response.status_code == 429:
            detail = "PokéWallet rate limit reached. Wait before trying again."
        raise RuntimeError(f"PokéWallet API error ({response.status_code}): {detail}")
    return response.json().get("results", [])

def clean_number(value):
    return re.sub(r"[^a-zA-Z0-9]", "", str(value or "")).lower()

def choose_match(results, card):
    wanted_name = str(card.get("name", "")).strip().lower()
    wanted_set = str(card.get("set_name", "")).strip().lower()
    wanted_code = str(card.get("set_code", "")).strip().lower()
    wanted_no = clean_number(card.get("card_number", ""))
    best, best_score = None, -1
    for item in results:
        info = item.get("card_info") or {}
        name = str(info.get("name", "")).lower()
        set_name = str(info.get("set_name", "")).lower()
        set_code = str(info.get("set_code", "")).lower()
        number = clean_number(info.get("card_number", ""))
        score = SequenceMatcher(None, wanted_name, name).ratio() * 4
        if wanted_no and number == wanted_no:
            score += 5
        elif wanted_no and number and (wanted_no in number or number in wanted_no):
            score += 2
        if wanted_code and wanted_code != "unknown" and wanted_code == set_code:
            score += 5
        if wanted_set and wanted_set != "unknown" and (wanted_set in set_name or set_name in wanted_set):
            score += 3
        if info.get("product_type", "card") != "card":
            score -= 10
        if score > best_score:
            best, best_score = item, score
    return best, best_score

def positive_number(obj, fields):
    for field in fields:
        value = obj.get(field) if isinstance(obj, dict) else None
        try:
            number = float(value)
            if number > 0:
                return number, field
        except (TypeError, ValueError):
            continue
    return None, None

def extract_prices(item, eur_gbp, usd_gbp, wanted_variant):
    cm_value = cm_basis = cm_variant = None
    cm_url = ""
    cm = item.get("cardmarket") or {}
    cm_prices = cm.get("prices") or []
    if cm_prices:
        preferred = "holo" if any(x in wanted_variant.lower() for x in ["holo", "foil"]) else "normal"
        ordered = sorted(cm_prices, key=lambda p: 0 if str(p.get("variant_type", "")).lower() == preferred else 1)
        for price in ordered:
            cm_value, cm_basis = positive_number(price, ["trend", "avg", "avg30", "avg7", "avg1"])
            if cm_value is not None:
                cm_variant = price.get("variant_type", "unspecified")
                break
    cm_url = cm.get("product_url", "")

    tcg_value = tcg_basis = tcg_variant = None
    tcg_url = ""
    tcg = item.get("tcgplayer") or {}
    tcg_prices = tcg.get("prices") or []
    if tcg_prices:
        wanted = wanted_variant.lower()
        def variant_rank(p):
            subtype = str(p.get("sub_type_name", "")).lower()
            if "reverse" in wanted and "reverse" in subtype:
                return 0
            if "holo" in wanted and "holofoil" in subtype:
                return 0
            if "normal" in wanted and subtype == "normal":
                return 0
            return 1
        for price in sorted(tcg_prices, key=variant_rank):
            tcg_value, tcg_basis = positive_number(price, ["market_price", "mid_price", "low_price"])
            if tcg_value is not None:
                tcg_variant = price.get("sub_type_name", "unspecified")
                break
    tcg_url = tcg.get("url", "")

    return {
        "CardMarket variant": cm_variant or "—",
        "CardMarket (€)": round(cm_value, 2) if cm_value is not None else None,
        "CardMarket basis": cm_basis or "No price",
        "CardMarket estimate (£)": round(cm_value * eur_gbp, 2) if cm_value is not None else None,
        "TCGPlayer variant": tcg_variant or "—",
        "TCGPlayer ($)": round(tcg_value, 2) if tcg_value is not None else None,
        "TCGPlayer basis": tcg_basis or "No price",
        "TCGPlayer estimate (£)": round(tcg_value * usd_gbp, 2) if tcg_value is not None else None,
        "CardMarket URL": cm_url,
        "TCGPlayer URL": tcg_url
    }

def price_card(card, key, eur_gbp, usd_gbp):
    name = str(card.get("name", "")).strip()
    set_name = str(card.get("set_name", "")).strip()
    set_code = str(card.get("set_code", "")).strip()
    number = str(card.get("card_number", "")).strip()
    queries = []
    if set_code and set_code.lower() != "unknown" and number and number.lower() != "unknown":
        queries.append(f"{set_code} {number}")
    if name and number and number.lower() != "unknown":
        queries.append(f"{name} {number}")
    if name:
        queries.append(name)

    results, seen = [], set()
    errors = []
    for query in queries:
        try:
            for result in poke_search(query, key):
                rid = result.get("id")
                if rid not in seen:
                    seen.add(rid)
                    results.append(result)
        except Exception as exc:
            errors.append(str(exc))
    if not results:
        raise RuntimeError(errors[0] if errors else "No catalogue matches found.")

    match, score = choose_match(results, card)
    if not match or score < 4:
        return {
            "AI card": name, "Matched card": "No confident match",
            "Set": set_name, "Number": number, "Match confidence": "Low",
            "Estimated value (£)": None, "Maximum buy at 70% (£)": None,
            "Price note": "Please check card details and search manually."
        }

    info = match.get("card_info") or {}
    prices = extract_prices(match, eur_gbp, usd_gbp, str(card.get("variant", "")))
    cm_gbp = prices["CardMarket estimate (£)"]
    tcg_gbp = prices["TCGPlayer estimate (£)"]
    # For a UK buyer, prefer the European CardMarket estimate when available.
    # TCGPlayer is shown separately as a cross-check, not blended into CardMarket.
    selected = cm_gbp if cm_gbp is not None else tcg_gbp
    source = "CardMarket" if cm_gbp is not None else ("TCGPlayer converted" if tcg_gbp is not None else "No market price")
    return {
        "AI card": name,
        "Matched card": info.get("name", "Unknown"),
        "Set": info.get("set_name", info.get("set_code", "Unknown")),
        "Number": info.get("card_number", "Unknown"),
        "Rarity": info.get("rarity", "Unknown"),
        "Match confidence": "Review match" if score < 8 else "Likely match",
        **prices,
        "Estimated value (£)": round(selected, 2) if selected is not None else None,
        "Valuation source": source,
        "Maximum buy at 70% (£)": round(selected * 0.70, 2) if selected is not None else None,
        "PokéWallet ID": match.get("id", "")
    }

st.title("🃏 Pokémon Deal Hunter")
st.caption("AI-assisted card identification and market-price lookup · Target buy price: 70% of estimated market value")

with st.sidebar:
    st.header("Buying strategy")
    target_pct = st.slider("Maximum purchase price", 40, 90, 70, 1, format="%d%%")
    opening_pct = st.slider("Opening offer (% of maximum)", 70, 100, 90, 1, format="%d%%")
    st.divider()
    eur_gbp = st.number_input("EUR → GBP conversion rate", 0.50, 1.50, 0.84, 0.01)
    usd_gbp = st.number_input("USD → GBP conversion rate", 0.50, 1.20, 0.74, 0.01)
    st.caption("Exchange rates are editable estimates. Check current rates before buying.")

openai_key = secret("OPENAI_API_KEY")
wallet_key = secret("POKEWALLET_API_KEY")
model = secret("OPENAI_MODEL", "gpt-4.1-mini")
df = load_data()

a, b, c, d = st.columns(4)
a.metric("Listings tracked", len(df))
b.metric("Buy-zone deals", int((df["Status"] == "BUY ZONE").sum()) if len(df) else 0)
c.metric("Needs negotiation", int((df["Status"] == "NEGOTIATE").sum()) if len(df) else 0)
market_total = pd.to_numeric(df["Market value (£)"], errors="coerce").fillna(0).sum() if len(df) else 0
d.metric("Tracked market value", f"£{market_total:,.2f}")

tab1, tab2, tab3, tab4 = st.tabs(["📷 AI card scanner", "🔎 Marketplace finder", "➕ Add a listing", "📊 Deal pipeline"])

with tab1:
    st.subheader("Identify cards and look up prices")
    if not openai_key:
        st.warning("Add OPENAI_API_KEY in Streamlit app Secrets.")
    if not wallet_key:
        st.warning("Add POKEWALLET_API_KEY in Streamlit app Secrets.")
    photo = st.file_uploader("Upload a clear photo of your cards", type=["jpg", "jpeg", "png"])
    if photo:
        st.image(photo, use_container_width=True)
    if st.button("Identify cards", type="primary", disabled=not (photo and openai_key and wallet_key)):
        with st.spinner("Reading card names, sets and numbers..."):
            try:
                st.session_state["identified"] = identify_cards(photo, openai_key, model)
                st.success(f"AI identified {len(st.session_state['identified'])} possible cards. Review details before pricing.")
            except Exception as exc:
                st.error(str(exc))
    if "identified" in st.session_state:
        st.markdown("**Review and correct the AI results before searching.**")
        edit_df = st.data_editor(pd.DataFrame(st.session_state["identified"]), use_container_width=True, hide_index=True, num_rows="dynamic")
        if st.button("Find market prices"):
            rows = []
            with st.spinner("Searching PokéWallet for exact card matches and both market sources..."):
                for _, row in edit_df.iterrows():
                    try:
                        rows.append(price_card(row.to_dict(), wallet_key, eur_gbp, usd_gbp))
                    except Exception as exc:
                        rows.append({"AI card": row.get("name", "Unknown"), "Estimated value (£)": None, "Price note": str(exc)})
            st.session_state["priced"] = rows
    if "priced" in st.session_state:
        results_df = pd.DataFrame(st.session_state["priced"])
        st.write("**Price results — verify the exact printing, finish and condition.**")
        display_cols = [c for c in [
            "AI card", "Matched card", "Set", "Number", "Rarity", "Match confidence",
            "CardMarket (€)", "CardMarket estimate (£)", "CardMarket basis",
            "TCGPlayer ($)", "TCGPlayer estimate (£)", "TCGPlayer basis",
            "Estimated value (£)", "Valuation source", "Maximum buy at 70% (£)",
            "Price note", "CardMarket URL", "TCGPlayer URL"
        ] if c in results_df.columns]
        st.dataframe(results_df[display_cols], use_container_width=True, hide_index=True)
        vals = pd.to_numeric(results_df.get("Estimated value (£)", pd.Series(dtype=float)), errors="coerce").dropna()
        total = float(vals.sum())
        st.metric("Sum of available estimates", f"£{total:,.2f}" if len(vals) else "No reliable price found")
        if len(vals):
            st.metric(f"{target_pct}% buying ceiling", f"£{total * target_pct / 100:,.2f}")
            st.metric(f"Suggested opening offer ({opening_pct}% of ceiling)", f"£{total * target_pct / 100 * opening_pct / 100:,.2f}")
        else:
            st.warning("No usable price was returned. Check the matched card, set, collector number and variant; do not treat £0 as the card's value.")
        st.download_button("Download valuation CSV", results_df.to_csv(index=False).encode(), "pokemon_card_valuation.csv", "text/csv")

        st.markdown("### eBay sold-price comparison")
        st.caption("Open eBay's sold/completed listings for the exact card, then enter comparable sold prices below. This avoids treating current asking prices as completed-sale evidence. eBay does not provide general public access to sold-price history through its standard Browse API, so this version does not scrape or claim to automatically retrieve sold prices.")
        sold_rows = []
        for idx, card_result in results_df.iterrows():
            card_label = str(card_result.get("Matched card") or card_result.get("AI card") or f"Card {idx+1}")
            set_label = str(card_result.get("Set") or "")
            number_label = str(card_result.get("Number") or "")
            search_text = " ".join(x for x in [card_label, set_label, number_label] if x and x.lower() != "nan")
            ebay_url = "https://www.ebay.co.uk/sch/i.html?_nkw=" + quote_plus(search_text) + "&LH_Sold=1&LH_Complete=1"
            with st.expander(f"{card_label} — add sold comparables", expanded=(len(results_df) == 1)):
                st.link_button("Open eBay sold listings", ebay_url)
                st.caption("Compare the same set, collector number, language, finish and similar condition. Ignore bundles, graded copies and listings with unclear card identity.")
                raw_prices = st.text_input("Sold prices in GBP (comma-separated)", key=f"sold_prices_{idx}", placeholder="e.g. 4.50, 5.00, 4.25")
                parsed = []
                for token in raw_prices.split(","):
                    try:
                        value = float(token.strip().replace("£", ""))
                        if value > 0:
                            parsed.append(value)
                    except ValueError:
                        pass
                if parsed:
                    median_sold = float(pd.Series(parsed).median())
                    sold_rows.append({"Card": card_label, "Comparable sales": len(parsed), "Median sold (£)": round(median_sold, 2), f"{target_pct}% sold-price ceiling (£)": round(median_sold * target_pct / 100, 2), "Prices entered (£)": ", ".join(f"£{x:.2f}" for x in parsed)})
                    st.metric("Median sold price", f"£{median_sold:,.2f}")
                    st.metric(f"{target_pct}% of median sold price", f"£{median_sold * target_pct / 100:,.2f}")
                    st.caption(f"Based on {len(parsed)} manually entered comparable sale(s). Median is used to reduce the effect of unusually high or low sales.")
        if sold_rows:
            sold_df = pd.DataFrame(sold_rows)
            st.markdown("**Sold-price comparison summary**")
            st.dataframe(sold_df, use_container_width=True, hide_index=True)
            st.download_button("Download sold comparisons CSV", sold_df.to_csv(index=False).encode(), "pokemon_ebay_sold_comparisons.csv", "text/csv")
        st.caption("PokéWallet prices are refreshed daily. CardMarket is shown in EUR and TCGPlayer in USD, converted using editable GBP exchange-rate estimates. Sold comparisons are manually entered from eBay UK completed/sold results; they are not a live eBay feed. Check exact printing, finish, language, condition, postage and date of sale before buying.")

with tab2:
    st.subheader("Find Pokémon listings on Facebook Marketplace")
    st.info("This version helps you search and assess listings, but does not automatically scrape Facebook or send messages. Open Facebook yourself, review the listing, then paste its details below.")
    with st.form("marketplace_search"):
        search_terms = st.text_input("What are you looking for?", value="pokemon cards")
        search_area = st.text_input("Location (e.g. Cumbernauld, Glasgow)", value="Cumbernauld")
        radius = st.selectbox("Search radius", ["10 miles", "20 miles", "40 miles", "60 miles", "100 miles"], index=2)
        search_submit = st.form_submit_button("Build Marketplace search", type="primary")
    if search_submit:
        query = " ".join(x for x in [search_terms.strip(), search_area.strip()] if x)
        fb_url = "https://www.facebook.com/marketplace/search/?query=" + quote_plus(query)
        st.link_button("Open Facebook Marketplace results", fb_url, use_container_width=True)
        st.caption(f"Search phrase: {query} · Set the location and {radius} radius in Facebook if it does not apply automatically.")
        st.markdown("**Useful searches to try**")
        examples = ["pokemon card collection", "pokemon binder", "pokemon bulk cards", "pokemon vintage cards", "pokemon sealed collection"]
        for term in examples:
            st.link_button(f"Search: {term}", "https://www.facebook.com/marketplace/search/?query=" + quote_plus(term + " " + search_area), use_container_width=True)

    st.divider()
    st.subheader("Assess a listing")
    st.write("Paste the asking price and your checked market value. Use the AI card scanner and eBay sold comparisons above to establish the value first.")
    quick_col1, quick_col2 = st.columns(2)
    quick_asking = quick_col1.number_input("Seller's asking price (£)", min_value=0.0, step=1.0, key="finder_asking")
    quick_market = quick_col2.number_input("Verified market value (£)", min_value=0.0, step=1.0, key="finder_market")
    if quick_market > 0:
        quick_ceiling = quick_market * target_pct / 100
        quick_offer = quick_ceiling * opening_pct / 100
        quick_status = "BUY ZONE" if quick_asking <= quick_ceiling else ("NEGOTIATE" if quick_asking <= quick_market else "ABOVE MARKET")
        st.metric("Deal assessment", quick_status)
        st.metric(f"Maximum buy price ({target_pct}%)", f"£{quick_ceiling:,.2f}")
        st.metric("Suggested opening offer", f"£{quick_offer:,.2f}")
        st.text_area("Suggested message — review and send yourself", value=f"Hi! Would you consider £{quick_offer:,.2f} for this? I'm happy to arrange a straightforward collection. No worries if not.", key="finder_message")
    st.caption("Deal checks are estimates, not guarantees. Account for condition, authenticity, postage, travel costs and resale fees. Never pay deposits outside the platform or share verification codes.")

with tab3:
    st.subheader("Add a Marketplace listing")
    with st.form("new_listing", clear_on_submit=True):
        title = st.text_input("Listing title")
        url = st.text_input("Marketplace listing URL")
        seller = st.text_input("Seller name (optional)")
        col1, col2 = st.columns(2)
        asking = col1.number_input("Asking price (£)", min_value=0.0, step=1.0)
        market = col2.number_input("Estimated market value (£)", min_value=0.0, step=1.0)
        condition = st.selectbox("Condition", ["Unknown", "Near mint", "Excellent", "Good", "Played", "Poor / damaged", "Mixed collection"])
        notes = st.text_area("Notes / cards identified")
        submitted = st.form_submit_button("Calculate deal", type="primary", use_container_width=True)
    if submitted:
        ceiling = round(market * target_pct / 100, 2)
        offer = round(ceiling * opening_pct / 100, 2)
        status = "BUY ZONE" if asking <= ceiling else ("NEGOTIATE" if asking <= market else "ABOVE MARKET")
        row = {
            "Added": datetime.now().strftime("%Y-%m-%d %H:%M"), "Listing": title or "Untitled listing",
            "Seller": seller, "URL": url, "Asking (£)": asking, "Market value (£)": market,
            "Target max (£)": ceiling, "Opening offer (£)": offer, "Condition": condition,
            "Status": status, "Notes": notes
        }
        df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
        save_data(df)
        st.success(f"Listing saved · {status}")
        st.metric("Maximum buy price", f"£{ceiling:,.2f}")
        st.metric("Suggested opening offer", f"£{offer:,.2f}")
        st.text_area("Suggested message — review and send yourself",
            value=f"Hi! Would you consider £{offer:,.2f} for this? I'm happy to arrange a straightforward collection. No worries if not.")

with tab4:
    st.subheader("Deal pipeline")
    if len(df):
        st.dataframe(df, use_container_width=True, hide_index=True)
        st.download_button("Download tracker CSV", df.to_csv(index=False).encode(), "pokemon_deal_tracker.csv", "text/csv")
    else:
        st.info("No listings tracked yet. Add one in the listing tab.")

st.divider()
st.caption("Version 6: adds Facebook Marketplace search-link builder and a quick deal assessor. Facebook listings are opened and reviewed manually; no scraping, automated seller messaging or purchasing.")
