// V6-02: cities by state for address forms. The state chosen controls the city suggestions; the city itself stays free text
// ("Other / type your city"), so no real place is ever blocked and older free-text cities keep loading and saving. The server
// validates the text again (backend/vendor_routes.py `_clean_city`).
//
// Data, loaded on demand (its own chunk, never in the main bundle):
//  - src/data/indiaCities.json: GeoNames "cities5000" (every Indian populated place over 5,000 people), grouped by state with
//    GeoNames admin1 codes. Source https://download.geonames.org/export/dump/ , licence CC BY 4.0 (https://www.geonames.org/).
//  - src/data/indiaLocations.js: the district list already used by the customer registration form; it adds district
//    headquarters GeoNames files under a different spelling (e.g. Shahjahanpur, Bahraich).

import { INDIAN_STATES } from "@/lib/vendorOptions";

// Two-letter codes older vendor records hold. Mirrors STATE_CODES in backend/vendor_onboarding.py (Programme 01, B-008).
export const STATE_CODES = {
  AN: "Andaman and Nicobar Islands", AP: "Andhra Pradesh", AR: "Arunachal Pradesh", AS: "Assam", BR: "Bihar", CH: "Chandigarh",
  CT: "Chhattisgarh", CG: "Chhattisgarh", DH: "Dadra and Nagar Haveli and Daman and Diu", DN: "Dadra and Nagar Haveli and Daman and Diu",
  DD: "Dadra and Nagar Haveli and Daman and Diu", DL: "Delhi", GA: "Goa", GJ: "Gujarat", HR: "Haryana", HP: "Himachal Pradesh",
  JK: "Jammu and Kashmir", JH: "Jharkhand", KA: "Karnataka", KL: "Kerala", LA: "Ladakh", LD: "Lakshadweep", MP: "Madhya Pradesh",
  MH: "Maharashtra", MN: "Manipur", ML: "Meghalaya", MZ: "Mizoram", NL: "Nagaland", OR: "Odisha", OD: "Odisha", PY: "Puducherry",
  PB: "Punjab", RJ: "Rajasthan", SK: "Sikkim", TN: "Tamil Nadu", TG: "Telangana", TS: "Telangana", TR: "Tripura", UP: "Uttar Pradesh",
  UT: "Uttarakhand", UK: "Uttarakhand", WB: "West Bengal",
};

const squash = (s) => String(s || "").split(/\s+/).filter(Boolean).join(" ");
const key = (s) => squash(s).toLowerCase();

/** The full state name for a stored value (canonical name in any letter case, or a two-letter code), or "". */
export function stateName(value) {
  const v = squash(value);
  if (!v) return "";
  if (v.length === 2 && STATE_CODES[v.toUpperCase()]) return STATE_CODES[v.toUpperCase()];
  return INDIAN_STATES.find((s) => s.toLowerCase() === v.toLowerCase()) || "";
}

/** Builds {state: [city, ...]} from the GeoNames JSON and the district list: whitespace collapsed, a district's bracketed
 *  alternative name dropped ("Purnia (Purnea)" -> "Purnia"), duplicates removed ignoring case, sorted. */
export function buildIndex(geo, districts) {
  const out = {};
  const states = new Set([...Object.keys(geo || {}), ...Object.keys(districts || {})]);
  states.forEach((st) => {
    const seen = new Map();
    const add = (name) => {
      const n = squash(String(name || "").replace(/\s*\([^)]*\)\s*/g, " "));
      if (n && !/[<>]/.test(n) && !seen.has(n.toLowerCase())) seen.set(n.toLowerCase(), n);
    };
    (geo?.[st] || []).forEach(add);
    (districts?.[st] || []).forEach(add);
    out[st] = [...seen.values()].sort((a, b) => a.localeCompare(b, "en", { sensitivity: "base" }));
  });
  return out;
}

let loading = null;
/** Loads the index once (lazy chunk). Resolves to {state: [city]}. */
export function loadCityIndex() {
  if (!loading) {
    loading = Promise.all([import("@/data/indiaCities.json"), import("@/data/indiaLocations")])
      .then(([geo, loc]) => buildIndex((geo.default || geo).states, loc.CITIES))
      .catch((e) => { loading = null; throw e; });
  }
  return loading;
}

/** The cities listed for a state value (name or legacy code). */
export function citiesFor(index, state) {
  return (index && index[stateName(state)]) || [];
}

/** The listed spelling of `city` in `list` (ignoring case and extra spaces), or null when it is not listed. */
export function matchCity(list, city) {
  const k = key(city);
  return (k && (list || []).find((c) => c.toLowerCase() === k)) || null;
}

/** Up to `limit` cities matching `query`: names starting with it first, then names containing it. */
export function filterCities(list, query, limit = 50) {
  const q = key(query);
  if (!q) return (list || []).slice(0, limit);
  const starts = [];
  const contains = [];
  for (const c of list || []) {
    const l = c.toLowerCase();
    if (l.startsWith(q)) starts.push(c);
    else if (l.includes(q)) contains.push(c);
    if (starts.length >= limit) break;
  }
  return [...starts, ...contains].slice(0, limit);
}

/** Whether a state change must clear the city. A city listed in the new state is kept. Otherwise it is cleared when it was
 *  chosen or typed for another state, or is listed under some other state. A legacy free-text city that never had a state is
 *  kept (nothing says it is wrong), so older records are not wiped by picking their state for the first time. */
export function cityIncompatible(index, city, newState, prevState) {
  if (!squash(city)) return false;
  if (matchCity(citiesFor(index, newState), city)) return false;
  if (stateName(prevState)) return true;
  return Object.values(index || {}).some((list) => matchCity(list, city));
}
