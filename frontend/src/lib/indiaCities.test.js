import { INDIAN_STATES } from "@/lib/vendorOptions";
import { buildIndex, cityIncompatible, citiesFor, filterCities, loadCityIndex, matchCity, stateName } from "@/lib/indiaCities";

// V6-02: the state controls the city suggestions; the city itself stays free text.
let idx;
beforeAll(async () => { idx = await loadCityIndex(); });

test("every state and union territory has a city list, and Uttar Pradesh shows its cities", () => {
  for (const s of INDIAN_STATES) expect([s, citiesFor(idx, s).length > 0]).toEqual([s, true]);
  const up = citiesFor(idx, "Uttar Pradesh");
  for (const c of ["Lucknow", "Kanpur", "Noida", "Ghaziabad", "Agra", "Varanasi", "Prayagraj", "Meerut", "Aligarh", "Bareilly",
    "Gorakhpur", "Shahjahanpur", "Bahraich", "Ayodhya"]) expect([c, up.includes(c)]).toEqual([c, true]);
  expect(up).not.toContain("Bengaluru");
  expect(citiesFor(idx, "Karnataka")).toContain("Bengaluru");
  expect(citiesFor(idx, "Karnataka")).not.toContain("Lucknow");
});

test("legacy two-letter codes and any letter case map to the state", () => {
  expect(stateName("UP")).toBe("Uttar Pradesh");
  expect(stateName("up")).toBe("Uttar Pradesh");
  expect(stateName(" uttar   pradesh ")).toBe("Uttar Pradesh");
  expect(stateName("TS")).toBe("Telangana");
  expect(stateName("ZZ")).toBe("");
  expect(stateName("")).toBe("");
  expect(citiesFor(idx, "UP")).toEqual(citiesFor(idx, "Uttar Pradesh"));
  expect(citiesFor(idx, "Atlantis")).toEqual([]);
});

test("matching ignores case and extra spaces; search puts names that start with the query first", () => {
  const up = citiesFor(idx, "UP");
  expect(matchCity(up, "  lucknow ")).toBe("Lucknow");
  expect(matchCity(up, "Old Free-Text Town")).toBeNull();
  const r = filterCities(up, "noi");
  expect(r[0]).toBe("Noida");
  expect(r).toContain("Greater Noida");
  expect(filterCities(up, "", 5)).toHaveLength(5);
});

test("the index merges sources, drops bracketed alternatives and duplicates, and never lists unsafe text", () => {
  const i = buildIndex({ X: ["Alpha", "beta", "Bad<x>"] }, { X: ["Beta", "Gamma (Old Name)", "Delta  Town"], Y: ["Only"] });
  expect(i.X).toEqual(["Alpha", "beta", "Delta Town", "Gamma"]);
  expect(i.Y).toEqual(["Only"]);
});

test("changing the state clears only a city that does not belong to it", () => {
  expect(cityIncompatible(idx, "Lucknow", "Uttar Pradesh", "Karnataka")).toBe(false);   // listed in the new state: kept
  expect(cityIncompatible(idx, "Lucknow", "Karnataka", "Uttar Pradesh")).toBe(true);    // another state's city: cleared
  expect(cityIncompatible(idx, "My Village", "Karnataka", "Uttar Pradesh")).toBe(true); // typed for the previous state: cleared
  expect(cityIncompatible(idx, "My Village", "Karnataka", "")).toBe(false);             // legacy text with no state: kept
  expect(cityIncompatible(idx, "Lucknow", "Karnataka", "")).toBe(true);                 // ...unless it is clearly elsewhere
  expect(cityIncompatible(idx, "", "Karnataka", "Uttar Pradesh")).toBe(false);
});
