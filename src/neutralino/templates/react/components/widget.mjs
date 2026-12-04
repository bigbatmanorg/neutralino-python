import { useState as e } from "react";
import { Button as t, Group as n, Text as r } from "@mantine/core";
import { jsx as i, jsxs as a } from "react/jsx-runtime";
// src/neutralino/templates/react/widget/src/Widget.jsx
function o({ props: o, emit: s }) {
	let [c, l] = e(o.start ?? 0);
	return /* @__PURE__ */ a(n, {
		className: "react-counter",
		gap: "sm",
		children: [/* @__PURE__ */ i(t, {
			className: "react-counter-button",
			onClick: () => {
				let e = c + 1;
				l(e), s("changed", { value: e });
			},
			children: o.label ?? "Increment"
		}), /* @__PURE__ */ i(r, {
			className: "react-counter-value",
			children: c
		})]
	});
}
window.NeutralinoUI.registerReactComponent("react-counter", o);
