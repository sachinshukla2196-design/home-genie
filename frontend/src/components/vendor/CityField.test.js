import React, { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { CityField } from "@/components/vendor/CityField";
import { loadCityIndex } from "@/lib/indiaCities";

// V6-02: the city picker lists the chosen state's cities and keeps a city that is not listed exactly as typed.
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

function Harness({ initialState, initialCity, onValue }) {
  const [city, setCity] = useState(initialCity);
  return <CityField label="City" state={initialState} value={city} onChange={(v) => { setCity(v); onValue(v); }} />;
}

async function mount(node) {
  await loadCityIndex();
  const el = document.createElement("div");
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => { root.render(node); });
  await act(async () => { await Promise.resolve(); });
  return { el, unmount: () => act(() => root.unmount()) };
}

const setInput = (input, value) => {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  setter.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
};

test("Uttar Pradesh: typing searches its cities and a click picks one", async () => {
  const onValue = jest.fn();
  const { el, unmount } = await mount(<Harness initialState="Uttar Pradesh" initialCity="" onValue={onValue} />);
  const input = el.querySelector('[data-testid="vp-city"]');
  expect(input.disabled).toBe(false);
  expect(input.getAttribute("role")).toBe("combobox");
  await act(async () => { input.focus(); setInput(input, "Luck"); });
  const options = [...el.querySelectorAll('[role="option"]')].map((o) => o.textContent);
  expect(options[0]).toBe("Lucknow");
  expect(el.querySelector('[data-testid="vp-city-other"]').textContent).toContain("Luck");
  const lucknow = [...el.querySelectorAll('[role="option"]')].find((o) => o.textContent === "Lucknow");
  await act(async () => { lucknow.click(); });
  expect(onValue).toHaveBeenLastCalledWith("Lucknow");
  expect(input.value).toBe("Lucknow");
  expect(el.querySelector('[role="listbox"]')).toBeNull();
  unmount();
});

test("a city that is not listed can be kept as typed (Other), with the keyboard", async () => {
  const onValue = jest.fn();
  const { el, unmount } = await mount(<Harness initialState="UP" initialCity="" onValue={onValue} />);
  const input = el.querySelector('[data-testid="vp-city"]');
  await act(async () => { input.focus(); setInput(input, "Qwxyz Khurd"); });
  expect(el.querySelectorAll('[role="option"]')).toHaveLength(1);           // only the "Other" option
  await act(async () => { input.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true })); });
  await act(async () => { input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); });
  expect(onValue).toHaveBeenLastCalledWith("Qwxyz Khurd");
  expect(el.querySelector('[data-testid="vp-city-hint"]').textContent).toContain("saved as you typed");
  unmount();
});

test("no state: the field waits for the state, but a legacy city without a state still shows and can be edited", async () => {
  const a = await mount(<Harness initialState="" initialCity="" onValue={() => {}} />);
  expect(a.el.querySelector('[data-testid="vp-city"]').disabled).toBe(true);
  a.unmount();
  const b = await mount(<Harness initialState="" initialCity="Old Free-Text Town" onValue={() => {}} />);
  const input = b.el.querySelector('[data-testid="vp-city"]');
  expect(input.disabled).toBe(false);
  expect(input.value).toBe("Old Free-Text Town");
  b.unmount();
});
