import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { Check, MapPin } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { citiesFor, filterCities, loadCityIndex, matchCity, stateName } from "@/lib/indiaCities";

/** V6-02: a searchable city picker whose suggestions come from the chosen state. The value stays free text: a city that is
 *  not listed is kept exactly as typed ("Other / type your city"), so nobody is blocked and older records keep their city.
 *  ARIA combobox pattern: arrow keys move through the list, Enter picks, Escape closes. */
export function CityField({ label, state, value, onChange, disabled, notice, testid = "vp-city", required }) {
  const uid = useId();
  const inputId = `${uid}-city`;
  const listId = `${uid}-list`;
  const [index, setIndex] = useState(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const box = useRef(null);

  useEffect(() => {
    let live = true;
    loadCityIndex().then((i) => { if (live) setIndex(i); }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, []);

  const st = stateName(state);
  const list = useMemo(() => citiesFor(index, state), [index, state]);
  const typed = (value || "").trim();
  const listed = matchCity(list, typed);
  const matches = useMemo(() => filterCities(list, listed ? "" : typed, 50), [list, typed, listed]);
  // the last option keeps a city that is not in the list, exactly as typed
  const options = typed && !listed ? [...matches.map((c) => ({ city: c })), { city: typed, other: true }] : matches.map((c) => ({ city: c }));
  const noState = !st && !typed;
  const off = disabled || noState;

  const choose = (city) => { onChange(city); setOpen(false); setActive(-1); };
  const onKey = (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) { setOpen(true); return; }
      const n = options.length;
      if (!n) return;
      setActive((a) => (e.key === "ArrowDown" ? (a + 1) % n : (a <= 0 ? n - 1 : a - 1)));
    } else if (e.key === "Enter" && open && active >= 0 && options[active]) {
      e.preventDefault();
      choose(options[active].city);
    } else if (e.key === "Escape" && open) {
      e.preventDefault();
      setOpen(false);
    }
  };

  let hint;
  if (notice) hint = notice;
  else if (!st) hint = typed ? "Choose the state to see its list of cities." : "Choose the state first: its cities are listed here.";
  else if (failed) hint = "The city list could not be loaded. Type your city.";
  else if (!index) hint = "Loading cities…";
  else if (listed) hint = null;
  else if (typed) hint = `Not in our list for ${st}. It will be saved as you typed it.`;
  else hint = `Search ${list.length} places in ${st}, or type yours if it is not listed.`;

  return (
    <div className="relative" ref={box}
      onBlur={(e) => { if (!box.current?.contains(e.relatedTarget)) setOpen(false); }}>
      <Label htmlFor={inputId} className="text-sm text-ink">{label}{required && <span className="text-danger"> *</span>}</Label>
      <Input id={inputId} value={value || ""} disabled={off} autoComplete="address-level2" maxLength={80}
        placeholder={noState ? "Choose the state first" : "Search or type your city"}
        role="combobox" aria-expanded={open && options.length > 0} aria-controls={listId} aria-autocomplete="list"
        aria-activedescendant={open && active >= 0 ? `${listId}-${active}` : undefined}
        aria-describedby={hint ? `${uid}-hint` : undefined}
        onChange={(e) => { onChange(e.target.value); setOpen(true); setActive(-1); }}
        onFocus={() => setOpen(true)} onClick={() => setOpen(true)} onKeyDown={onKey}
        className="mt-1.5" data-testid={testid} />
      {open && !off && options.length > 0 && (
        <ul id={listId} role="listbox" aria-label={st ? `Cities in ${st}` : "Cities"} data-testid={`${testid}-options`}
          className="absolute left-0 right-0 z-30 mt-1 max-h-64 overflow-auto rounded-xl border bg-popover p-1 text-sm text-popover-foreground shadow-md">
          {options.map((o, i) => (
            <li key={o.other ? "__other" : o.city} id={`${listId}-${i}`} role="option" aria-selected={i === active || (!o.other && o.city === listed)}
              tabIndex={-1} data-testid={o.other ? `${testid}-other` : undefined}
              onMouseDown={(e) => e.preventDefault()} onClick={() => choose(o.city)} onMouseEnter={() => setActive(i)}
              className={`flex cursor-pointer items-center gap-2 rounded-lg px-3 py-2 ${i === active ? "bg-hg-gold/15" : ""} ${o.other ? "mt-1 border-t border-hg-gold/20 pt-2" : ""}`}>
              {o.other
                ? <><MapPin size={14} aria-hidden className="shrink-0 text-hg-gold" /><span>Other: use “{o.city}” (my city is not listed)</span></>
                : <><Check size={14} aria-hidden className={`shrink-0 ${o.city === listed ? "opacity-100" : "opacity-0"}`} /><span>{o.city}</span></>}
            </li>
          ))}
          {/* V6 review L5: CC BY 4.0 attribution for the suggestions (GeoNames data, filtered and merged) */}
          <li role="presentation" className="px-3 pb-1 pt-2 text-[11px] text-muted2" data-testid={`${testid}-attribution`}>
            City suggestions: <a href="https://www.geonames.org/" target="_blank" rel="noopener noreferrer" className="underline">GeoNames</a>,{" "}
            <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer" className="underline">CC BY 4.0</a> (modified)
          </li>
        </ul>
      )}
      {hint && <p id={`${uid}-hint`} className="mt-1 text-xs text-muted2" data-testid={`${testid}-hint`}>{hint}</p>}
    </div>
  );
}

export default CityField;
