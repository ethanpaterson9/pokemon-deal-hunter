import streamlit as st
import pandas as pd
import requests, json, base64, re
from datetime import datetime
from pathlib import Path

DB = Path("listings.csv")
st.set_page_config(page_title="Pokémon Deal Hunter", page_icon="🃏", layout="wide")

def load_data():
    if DB.exists():
        try: return pd.read_csv(DB)
        except Exception: pass
    return pd.DataFrame(columns=["Added","Listing","Seller","URL","Asking (£)","Market value (£)","Target max (£)","Opening offer (£)","Condition","Status","Notes"])

def save_data(df): df.to_csv(DB, index=False)

def secret(name):
    try: return st.secrets.get(name, "")
    except Exception: return ""

def identify_cards(upload, key, model):
    data_url = f"data:{upload.type or 'image/jpeg'};base64,{base64.b64encode(upload.getvalue()).decode()}"
    prompt = """Identify every clearly visible Pokémon TCG card. Return ONLY JSON:
{"cards":[{"name":"card name","set_name":"set or unknown","card_number":"collector number or unknown","variant":"normal/holo/reverse holo/1st edition/unknown","language":"English/Japanese/other/unknown","confidence":"high/medium/low","visual_notes":"brief notes"}]}
Do not guess unreadable details. Mark uncertain fields unknown. Do not infer authenticity or condition."""
    payload = {"model": model, "input": [{"role":"user","content":[
        {"type":"input_text","text":prompt},
        {"type":"input_image","image_url":data_url,"detail":"high"}
    ]}]}
    r = requests.post("https://api.openai.com/v1/responses",
        headers={"Authorization":f"Bearer {key}","Content-Type":"application/json"},
        json=payload, timeout=120)
    if not r.ok: raise RuntimeError(f"OpenAI API error ({r.status_code}): {r.text[:400]}")
    body = r.json()
    out = body.get("output_text","")
    if not out:
        for item in body.get("output",[]):
            for part in item.get("content",[]):
                if part.get("type")=="output_text": out += part.get("text","")
    match = re.search(r"\{.*\}", out, re.S)
    if not match: raise RuntimeError("No readable card data returned. Try a closer, clearer photo.")
    return json.loads(match.group(0)).get("cards", [])

def wallet_search(query, key):
    r = requests.get("https://api.pokewallet.io/search", params={"q":query,"limit":10},
        headers={"X-API-Key":key}, timeout=30)
    if not r.ok: raise RuntimeError(f"PokéWallet API error ({r.status_code}): {r.text[:300]}")
    return r.json().get("results",[])

def to_price(item, fx):
    info = item.get("card_info",{})
    cm = item.get("cardmarket") or {}
    prices = cm.get("prices") or []
    chosen = next((p for p in prices if p.get("variant_type")=="holo"), None)
    if not chosen: chosen = next((p for p in prices if p.get("variant_type")=="normal"), None)
    if not chosen and prices: chosen = prices[0]
    eur, basis = None, ""
    if chosen:
        for f in ("trend","avg30","avg7","avg"):
            if isinstance(chosen.get(f),(int,float)) and chosen[f] > 0:
                eur, basis = float(chosen[f]), f
                break
    return {"Card":info.get("name","Unknown"),"Set":info.get("set_name") or info.get("set_code","Unknown"),
        "Number":info.get("card_number","Unknown"),"Rarity":info.get("rarity","Unknown"),
        "CardMarket (€)":eur,"Estimated value (£)":round(eur*fx,2) if eur is not None else None,
        "Price basis":f"CardMarket {basis}" if eur is not None else "No CardMarket price",
        "CardMarket URL":cm.get("product_url",""),"TCGPlayer URL":(item.get("tcgplayer") or {}).get("url",""),
        "Match ID":item.get("id","")}

st.title("🃏 Pokémon Deal Hunter")
st.caption("AI-assisted card identification and market-price lookup · Target buy price: 70% of estimated value")

with st.sidebar:
    st.header("Buying strategy")
    target_pct = st.slider("Maximum purchase price",40,90,70,1,format="%d%%")
    opening_pct = st.slider("Opening offer (% of maximum)",70,100,90,1,format="%d%%")
    st.divider()
    fx = st.number_input("EUR → GBP conversion rate",0.50,1.50,0.84,0.01,
        help="Editable estimate. Check a current exchange rate before buying.")

openai_key, wallet_key = secret("OPENAI_API_KEY"), secret("POKEWALLET_API_KEY")
model = secret("OPENAI_MODEL") or "gpt-6.1-terra"
df = load_data()

a,b,c,d = st.columns(4)
a.metric("Listings tracked",len(df))
b.metric("Buy-zone deals",int((df["Status"]=="BUY ZONE").sum()) if len(df) else 0)
c.metric("Needs negotiation",int((df["Status"]=="NEGOTIATE").sum()) if len(df) else 0)
market_total = pd.to_numeric(df.get("Market value (£)",pd.Series(dtype=float)),errors="coerce").fillna(0).sum() if len(df) else 0
d.metric("Tracked market value",f"£{market_total:,.2f}")

t1,t2,t3 = st.tabs(["📷 AI card scanner","➕ Add a listing","📊 Deal pipeline"])
with t1:
    st.subheader("Identify cards and look up prices")
    if not openai_key: st.warning("Add OPENAI_API_KEY in Streamlit app Secrets.")
    if not wallet_key: st.warning("Add POKEWALLET_API_KEY in Streamlit app Secrets.")
    photo = st.file_uploader("Upload a clear photo of your cards",type=["jpg","jpeg","png"])
    if photo: st.image(photo,use_container_width=True)
    if st.button("Identify cards",type="primary",disabled=not(photo and openai_key and wallet_key)):
        with st.spinner("Reading card names, sets and numbers..."):
            try:
                found = identify_cards(photo,openai_key,model)
                st.session_state["identified"] = found
                st.success(f"AI identified {len(found)} possible cards. Review the details before pricing.")
            except Exception as e: st.error(str(e))
    if "identified" in st.session_state:
        st.markdown("**Review and correct the AI results before searching.**")
        ed = st.data_editor(pd.DataFrame(st.session_state["identified"]),use_container_width=True,hide_index=True,num_rows="dynamic")
        if st.button("Find market prices"):
            output=[]
            with st.spinner("Searching the Pokémon card catalogue..."):
                for _,row in ed.iterrows():
                    name=str(row.get("name","")).strip()
                    number=str(row.get("card_number","")).strip()
                    setname=str(row.get("set_name","")).strip()
                    query=" ".join(x for x in [name,number if number.lower()!="unknown" else "",setname if setname.lower()!="unknown" else ""] if x)
                    try:
                        matches=wallet_search(query,wallet_key)
                        output.append(to_price(matches[0],fx) if matches else {"Card":name,"Set":setname,"Number":number,"Estimated value (£)":None,"Price basis":"No catalogue match"})
                    except Exception as e: st.error(f"{name}: {e}")
            st.session_state["priced"]=output
    if "priced" in st.session_state:
        prices=pd.DataFrame(st.session_state["priced"])
        st.write("**Price results — verify the exact printing and finish.**")
        st.dataframe(prices.drop(columns=["Match ID"],errors="ignore"),use_container_width=True,hide_index=True)
        vals=pd.to_numeric(prices.get("Estimated value (£)",pd.Series(dtype=float)),errors="coerce").dropna()
        total=float(vals.sum())
        x,y=st.columns(2)
        x.metric("Sum of returned estimates",f"£{total:,.2f}")
        y.metric(f"{target_pct}% buying ceiling",f"£{total*target_pct/100:,.2f}")
        st.download_button("Download valuation CSV",prices.to_csv(index=False).encode(),"pokemon_card_valuation.csv","text/csv")
        st.caption("Catalogue estimates are not guaranteed UK sold prices. Search may select the wrong printing or variant; check card identity, language, finish, condition and actual sold comparables.")

with t2:
    st.subheader("Add a Marketplace listing")
    with st.form("new_listing",clear_on_submit=True):
        title=st.text_input("Listing title")
        url=st.text_input("Marketplace listing URL")
        seller=st.text_input("Seller name (optional)")
        x,y=st.columns(2)
        asking=x.number_input("Asking price (£)",min_value=0.0,step=1.0)
        market=y.number_input("Estimated market value (£)",min_value=0.0,step=1.0)
        condition=st.selectbox("Condition",["Unknown","Near mint","Excellent","Good","Played","Poor / damaged","Mixed collection"])
        notes=st.text_area("Notes / cards identified")
        submitted=st.form_submit_button("Calculate deal",type="primary",use_container_width=True)
    if submitted:
        ceiling=round(market*target_pct/100,2)
        offer=round(ceiling*opening_pct/100,2)
        status="BUY ZONE" if asking<=ceiling else ("NEGOTIATE" if asking<=market else "ABOVE MARKET")
        row={"Added":datetime.now().strftime("%Y-%m-%d %H:%M"),"Listing":title or "Untitled listing","Seller":seller,"URL":url,
            "Asking (£)":asking,"Market value (£)":market,"Target max (£)":ceiling,"Opening offer (£)":offer,
            "Condition":condition,"Status":status,"Notes":notes}
        df=pd.concat([df,pd.DataFrame([row])],ignore_index=True); save_data(df)
        st.success(f"Listing saved · {status}")
        st.metric("Maximum buy price",f"£{ceiling:,.2f}")
        st.metric("Suggested opening offer",f"£{offer:,.2f}")
        st.text_area("Suggested message — review and send yourself",value=f"Hi! Would you consider £{offer:,.2f} for this? I'm happy to arrange a straightforward collection. No worries if not.")

with t3:
    st.subheader("Deal pipeline")
    if len(df):
        st.dataframe(df,use_container_width=True,hide_index=True)
        st.download_button("Download tracker CSV",df.to_csv(index=False).encode(),"pokemon_deal_tracker.csv","text/csv")
    else: st.info("No listings tracked yet. Add one in the listing tab.")

st.divider()
st.caption("v3: AI identification is best-effort, not proof of authenticity or condition. CardMarket prices are daily EUR references converted with your chosen GBP rate. No Facebook scraping, automated messaging or purchases.")
