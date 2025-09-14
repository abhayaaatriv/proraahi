import os, json, time
from flask import Flask, request, render_template, jsonify
from dotenv import load_dotenv
import requests
import google.genai as genai

load_dotenv()
app = Flask(__name__)

GEMINI_API_KEY    = os.getenv("GEMINI_API_KEY")
OPENWEATHER_KEY   = os.getenv("OPENWEATHER_API_KEY")
GOOGLE_PLACES_KEY = os.getenv("GOOGLE_MAPS_API_KEY")

if not GEMINI_API_KEY:
    raise RuntimeError("Set GEMINI_API_KEY in .env")

client = genai.Client(api_key=GEMINI_API_KEY)

# ----------------- Tools -----------------
def weather(city, state="Jharkhand", country="IN"):
    url = "https://api.openweathermap.org/data/2.5/weather"
    q = f"{city},{state},{country}"
    r = requests.get(url, params={"q": q, "appid": OPENWEATHER_KEY, "units":"metric"}, timeout=15)
    r.raise_for_status()
    d = r.json()
    return {
        "location": q,
        "temp_c": d.get("main",{}).get("temp"),
        "feels_like_c": d.get("main",{}).get("feels_like"),
        "humidity": d.get("main",{}).get("humidity"),
        "wind_mps": d.get("wind",{}).get("speed"),
        "summary": (d.get("weather") or [{}])[0].get("description")
    }

def hospitals_near(lat, lng, radius_m=5000, max_results=10):
    url = "https://maps.googleapis.com/maps/api/place/nearbysearch/json"
    p = {"key": GOOGLE_PLACES_KEY, "location": f"{lat},{lng}", "radius": radius_m, "type":"hospital"}
    r = requests.get(url, params=p, timeout=15)
    d = r.json()
    out = []
    for it in d.get("results", [])[:max_results]:
        out.append({
            "name": it.get("name"),
            "rating": it.get("rating"),
            "address": it.get("vicinity"),
            "lat": it.get("geometry",{}).get("location",{}).get("lat"),
            "lng": it.get("geometry",{}).get("location",{}).get("lng"),
            "place_id": it.get("place_id")
        })
    return out

def safety(city):
    w = weather(city)
    tips = []
    if (w.get("wind_mps") or 0) > 12: tips.append("High winds — avoid trees & tin structures.")
    if "rain" in (w.get("summary") or "").lower(): tips.append("Heavy rain — carry rain gear; avoid waterlogging.")
    if (w.get("temp_c") or 0) > 38: tips.append("Heat alert — hydrate; limit noon–3pm outdoors.")
    return {"conditions": w, "advice": tips}

GUIDES = [
    {"id":"G101","name":"Ritesh","city":"Ranchi","langs":["Hindi","English"],"price_per_hr":600,"rating":4.7,"available":True},
    {"id":"G102","name":"Anita","city":"Jamshedpur","langs":["Hindi","English"],"price_per_hr":550,"rating":4.6,"available":True},
    {"id":"G103","name":"Sanjay","city":"Deoghar","langs":["Hindi"],"price_per_hr":450,"rating":4.2,"available":False},
]
def guides(city, lang=None):
    city = city.lower()
    return [g for g in GUIDES if g["city"].lower()==city and g["available"] and (not lang or lang in g["langs"])]

def book_guide(guide_id, hours:int, user_name:str):
    for g in GUIDES:
        if g["id"]==guide_id and g["available"]:
            g["available"]=False
            return {"status":"confirmed","booking_id":f"BKG-{int(time.time())}","guide":g,"hours":hours,"amount":g["price_per_hr"]*hours}
    return {"status":"unavailable"}

ATTRACTIONS=[{"name":"Patratu Valley","city":"Ranchi","type":"eco-park"},{"name":"Hundru Falls","city":"Ranchi","type":"waterfall"},{"name":"Jubilee Park","city":"Jamshedpur","type":"park"}]
FESTIVALS=[{"name":"Sarhul","month":4,"city":"Ranchi"},{"name":"Karma","month":9,"city":"Ranchi"},{"name":"Tusu Parab","month":1,"city":"Jamshedpur"}]
ARTISTS=[{"name":"Sohrai Collective","city":"Hazaribagh","art":"Sohrai"},{"name":"Dokra Guild","city":"Ranchi","art":"Dokra"}]
def list_attractions(city): return [a for a in ATTRACTIONS if a["city"].lower()==city.lower()]
def list_festivals(city):   return [f for f in FESTIVALS if f["city"].lower()==city.lower()]
def list_artists(city):     return [a for a in ARTISTS if a["city"].lower()==city.lower()]

FEEDBACK=[]
def submit_feedback(entity_type, entity_name, rating:float, comment:str=""):
    FEEDBACK.append({"type":entity_type,"name":entity_name,"rating":rating,"comment":comment,"ts":int(time.time())})
    return {"status":"received"}

# ---- Ticket booking “provider” (pluggable) ----
# By default this returns an actionable URL to complete purchase on the official site/app.
def book_ticket(provider:str, kind:str, origin:str=None, destination:str=None, date:str=None, headcount:int=1, meta:dict=None):
    # Stub: replace with approved provider SDKs later.
    links = {
        "train": "https://www.irctc.co.in/nget/train-search",
        "events": "https://www.bookmyshow.com/explore/home/dhanbad",
        "parks": "https://jharkhandtourism.gov.in/"
    }
    return {
        "status":"needs_user_action",
        "provider": provider or "official_portal",
        "kind": kind,
        "recommended_url": links.get(kind, links["events"]),
        "note": "For compliance and payments, complete the booking on the official portal. This app can pre-fill/search & then deep-link."
    }

# ----------------- Gemini tool schema -----------------
TOOLS = [
  {"name":"get_weather","parameters":{"type":"OBJECT","properties":{"city":{"type":"STRING"}},"required":["city"]}},
  {"name":"nearby_healthcare","parameters":{"type":"OBJECT","properties":{"lat":{"type":"NUMBER"},"lng":{"type":"NUMBER"},"radius_m":{"type":"NUMBER","nullable":True}},"required":["lat","lng"]}},
  {"name":"safety_alerts","parameters":{"type":"OBJECT","properties":{"city":{"type":"STRING"}},"required":["city"]}},
  {"name":"search_guides","parameters":{"type":"OBJECT","properties":{"city":{"type":"STRING"},"lang":{"type":"STRING","nullable":True}},"required":["city"]}},
  {"name":"book_guide","parameters":{"type":"OBJECT","properties":{"guide_id":{"type":"STRING"},"hours":{"type":"NUMBER"},"user_name":{"type":"STRING"}},"required":["guide_id","hours","user_name"]}},
  {"name":"list_attractions","parameters":{"type":"OBJECT","properties":{"city":{"type":"STRING"}},"required":["city"]}},
  {"name":"list_festivals","parameters":{"type":"OBJECT","properties":{"city":{"type":"STRING"}},"required":["city"]}},
  {"name":"list_artists","parameters":{"type":"OBJECT","properties":{"city":{"type":"STRING"}},"required":["city"]}},
  {"name":"submit_feedback","parameters":{"type":"OBJECT","properties":{"entity_type":{"type":"STRING"},"entity_name":{"type":"STRING"},"rating":{"type":"NUMBER"},"comment":{"type":"STRING","nullable":True}},"required":["entity_type","entity_name","rating"]}},
  {"name":"book_ticket","parameters":{"type":"OBJECT","properties":{
      "provider":{"type":"STRING","nullable":True},
      "kind":{"type":"STRING"},                # "train" | "events" | "parks"
      "origin":{"type":"STRING","nullable":True},
      "destination":{"type":"STRING","nullable":True},
      "date":{"type":"STRING","nullable":True},# YYYY-MM-DD
      "headcount":{"type":"NUMBER","nullable":True},
      "meta":{"type":"OBJECT","nullable":True}
  },"required":["kind"]}}
]
IMPL = {
  "get_weather": lambda **a: weather(**a),
  "nearby_healthcare": lambda **a: hospitals_near(**a),
  "safety_alerts": lambda **a: safety(**a),
  "search_guides": lambda **a: guides(**a),
  "book_guide": lambda **a: book_guide(**a),
  "list_attractions": lambda **a: list_attractions(**a),
  "list_festivals": lambda **a: list_festivals(**a),
  "list_artists": lambda **a: list_artists(**a),
  "submit_feedback": lambda **a: submit_feedback(**a),
  "book_ticket": lambda **a: book_ticket(**a),
}

SYSTEM = """You are 'Jharkhand Travel & Safety Agent'.
Priorities:
1) Help the user book tickets VIA OFFICIAL PROVIDERS (return a deep link & what will be prefilled).
2) Weather + simple safety alerts for Jharkhand.
3) Nearby healthcare (lat/lng) and practical tips.
4) Uber-style guides: search & book (mock).
5) Attractions/eco-parks, festivals (Sarhul, Karma, Tusu Parab), local artists (Sohrai, Dokra), and schemes pointers.
6) Personalized itineraries (age/gender/season/interest).
7) Collect feedback/ratings.

Always call tools when useful.
Explain that train ticket purchase must be completed on the official portal; we only deep-link and prefill search for compliance."""

def run_agent(prompt:str):
    first = client.models.generate_content(
        model="gemini-2.5-flash",
        config={"tools":[{"function_declarations": TOOLS}],"temperature":0.3},
        contents=[{"role":"system","parts":[SYSTEM]},{"role":"user","parts":[prompt]}]
    )

    tool_calls = getattr(first, "tool_calls", []) or []
    results = []
    for call in tool_calls:
        fn = IMPL.get(call.name)
        args = call.args or {}
        try:
            out = fn(**args) if fn else {"error": "unknown_tool"}
        except Exception as e:
            out = {"error": str(e)}
        results.append({"tool_call_id": call.id, "name": call.name, "output": out})

    if results:
        follow = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                {"role":"system","parts":[SYSTEM]},
                {"role":"user","parts":[prompt]},
                {"role":"tool","parts":[json.dumps(results)]}
            ]
        )
        return {"text": follow.text, "tools": results}

    return {"text": first.text, "tools": []}

# ----------------- HTTP -----------------
@app.get("/")
def index(): return render_template("index.html")

@app.post("/api/ask")
def ask():
    q = (request.get_json(force=True).get("q") or "").strip()
    if not q: return jsonify({"error":"Empty query"}), 400
    return jsonify(run_agent(q))

if __name__ == "__main__":
    app.run(debug=True)