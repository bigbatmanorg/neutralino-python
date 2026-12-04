import { useState as e } from "react";
import { Button as t, useMantineTheme as n } from "@mantine/core";
import { useCounter as r } from "@mantine/hooks";
import { jsx as i, jsxs as a } from "react/jsx-runtime";
// tests/ui/fixtures/hybrid/react-widget/Widget.jsx
function o({ props: o, emit: s }) {
	let [c, l] = e(o.start ?? 0), [u, d] = r(0), f = n();
	return /* @__PURE__ */ i("div", {
		className: "react-widget",
		"data-primary": f.primaryColor,
		"data-hook": u,
		children: /* @__PURE__ */ a(t, {
			className: "react-widget-btn",
			onClick: () => {
				l(c + 1), d.increment(), s("inc", { n: c + 1 });
			},
			children: [
				o.label ?? "React",
				" ",
				c
			]
		})
	});
}
window.NeutralinoUI.registerReactComponent("react-widget", o);
