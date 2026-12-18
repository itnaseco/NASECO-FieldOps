frappe.provide("naseco_fieldopsbackend");
naseco_fieldopsbackend.workAnalysisView = function (
	root,
	onLoaded = () => {},
	onNavigate = () => {}
) {
	let snapshot,
		printing = false,
		map,
		timer,
		request = 0;
	const api = "naseco_fieldopsbackend.naseco_fieldopsbackend.page.work_analysis.work_analysis.";
	const colors = {
		Accepted: "#16804a",
		Reported: "#2489df",
		Returned: "#df8700",
		Rejected: "#ce3838",
	};
	const esc = (x) => frappe.utils.escape_html(String(x ?? "—"));
	const fmt = (x) =>
		typeof x === "number"
			? x.toLocaleString(undefined, { maximumFractionDigits: 3 })
			: x ?? "—";

	return {
		run,
		print: printReport,
		resize: () => map?.invalidateSize(),
		destroy() {
			request++;
			clearInterval(timer);
			map?.remove();
			map = null;
		},
	};
	function sameUnit(rows, index) {
		return Boolean(rows[0]?.[index]) && rows.every((row) => row[index] === rows[0][index]);
	}

	function showCoverage(data) {
		const section = $("<section class='wa-coverage'>").appendTo(root);
		$("<h4>").text(__("Accepted activity coverage")).appendTo(section);
		if (!data.activities.length) {
			$("<p>").text(__("No accepted work matches these filters.")).appendTo(section);
			return;
		}
		const plots = new Map(data.rows.map((r) => [r.crop_cycle, r.plot_label || r.plot]));
		for (const [cycle, stage, name, , worked, remaining, percent] of data.activities) {
			const row = $("<div class='wa-activity'>").appendTo(section);
			const heading = $("<div class='wa-heading'>").appendTo(row);
			$("<strong>").text(name).appendTo(heading);
			const context = [plots.get(cycle), stage, cycle].filter(Boolean).join(" · ");
			$("<small>").text(context).appendTo(row);
			if (!Number.isFinite(percent)) {
				$("<span>").text(__("Coverage unavailable")).appendTo(heading);
				continue;
			}
			const value = Math.min(100, Math.max(0, percent));
			const label = value.toLocaleString(undefined, { maximumFractionDigits: 1 }) + "%";
			$("<strong>").text(label).appendTo(heading);
			const track = $("<div class='wa-track' role='progressbar'>")
				.attr({ "aria-label": name + " / " + context, "aria-valuenow": value,
					"aria-valuemin": 0, "aria-valuemax": 100 })
				.appendTo(row);
			$("<div>").css("width", value + "%").appendTo(track);
			$("<small>").text(
				fmt(worked) + " of " + fmt(worked + remaining) + " ha covered  |  " +
				fmt(Math.max(0, remaining)) + " ha remaining"
			).appendTo(row);
		}
	}

	function table(title, heads, rows, sums) {
		const section = $("<section>").appendTo(root);
		$("<h4>").text(title).appendTo(section);
		if (!rows.length) {
			section.append("<p>No matching entries</p>");
			return;
		}
		const grid = $("<table class='table table-bordered'>").appendTo(
			$("<div class='wa-scroll'>").appendTo(section)
		);
		grid.append(
			"<thead><tr>" +
				heads
					.split("|")
					.map((h) => "<th>" + esc(h) + "</th>")
					.join("") +
				"</tr></thead>"
		);
		const body = $("<tbody>").appendTo(grid);
		for (const row of rows) {
			const tr = $("<tr>").appendTo(body);
			row.forEach((v) => $("<td>").text(fmt(v)).appendTo(tr));
		}
		// A missing value is unknown. Never add quantities across unlike units.
		if (!sums.some((i) => rows.every((row) => Number.isFinite(row[i])))) return;
		const total = $("<tr class='wa-total'>").appendTo(body);
		heads.split("|").forEach((_, i) => {
			const cell = $("<td>").appendTo(total);
			if (!i) return cell.text(__("Total"));
			if (!sums.includes(i) || !rows.every((row) => Number.isFinite(row[i]))) return;
			cell.text(fmt(rows.reduce((sum, row) => sum + row[i], 0)));
		});
	}
	async function run(f) {
		snapshot = null;
		const id = ++request;

		clearInterval(timer);
		map?.remove();
		map = null;
		root.text("Loading work reports…");
		try {
			const d = await frappe.xcall(api + "analyse", { filters: f });
			if (id !== request) return;
			if (!d?.rows?.length) {
				root.text("No accessible work reports match these filters.");
				return;
			}
			snapshot = d;
			onLoaded(f);
			root.empty();
			if (d.invalid.length)
				$("<p class='text-danger'>")
					.text(
						"Incomplete coverage. Missing or invalid boundaries for " +
							d.invalid.join(", ")
					)
					.appendTo(root);
			const panel = $(
				"<section class='wa-panel'><h4>Worked portions</h4></section>"
			).appendTo(root);
			showCoverage(d);
			if (d.rows.some((row) => row.resource_pricing === "Pending")) {
				$("<p class='wa-resource-note text-warning'>")
					.text(__("Some work is awaiting prices. Incomplete costs are shown as a dash."))
					.appendTo(root);
			}
			root.append(
				"<p class='wa-resource-note'>Plan and posted issues cover the full stage. Labour and provisions include accepted and pending work within the filters. Rate is the amount per unit of reported quantity. The difference is not warehouse stock. Expected use assumes the stage rate applies to the verified footprint.</p>"
			);
			table(
				"Stage inputs",
				"Cycle|Stage|Item name|Unit|Plan|Issued|Accepted|Pending|Issued less accepted|Expected|Variance|Accepted rate|Accepted amount",
				d.inputs, sameUnit(d.inputs, 3) ? [4, 5, 6, 7, 8, 9, 10, 12] : [12]
			);
			for (const kind of ["Labour", "Provision"]) {
				const resources = d.resources.filter((x) => x[0] === kind);
				table(
					kind === "Labour" ? kind : "Provisions",
					"Item name|Unit|Rate|Quantity|Amount" +
						(kind === "Labour" ? "|Worker attendances" : ""),
					resources.map(([, item, unit, quantity, amount, workers]) => {
						const rate = quantity && Number.isFinite(amount) ? amount / quantity : null;
						const row = [item, unit, rate, quantity, amount];
						if (kind === "Labour") row.push(workers);
						return row;
					}),
					sameUnit(resources, 2) ? [3, 4, 5] : [4, 5]
				);
			}
			try {
				if (!window.L?.map)
					await Promise.all([
						frappe.require("leaflet.bundle.js"),
						frappe.require("leaflet.bundle.css"),
					]);
				if (id === request) draw(panel, d, window.L);
			} catch (e) {
				panel.append(
					"<p>Map unavailable. The analysis tables are still available.</p>"
				);
				console.error(e);
			}
		} catch (e) {
			if (id === request)
				root.text("Could not load this report. Check the filters and permissions.");
			console.error(e);
		}
	}
	async function printReport(summary) {
		if (!snapshot || printing) return;
		printing = true;
		const data = snapshot;
		const frame = document.createElement("iframe");
		frame.style.cssText =
			"position:fixed;left:-12000px;top:0;width:1000px;height:760px;border:0";
		frame.title = "Work analysis print preview";
		document.body.appendChild(frame);
		const doc = frame.contentDocument;
		let paperMap;
		const cleanup = () => {
			paperMap?.remove();
			frame.remove();
			printing = false;
		};
		try {
			doc.title = "Work and Resource Analysis";
			const style = doc.createElement("style");
			style.textContent = `
 @page{size:A4 landscape;margin:10mm}
 *{box-sizing:border-box;print-color-adjust:exact;-webkit-print-color-adjust:exact}
 body{margin:0;color:#152e2c;font:10pt Arial,sans-serif}
 h1{font-size:16pt;margin:0 0 6px}h4{font-size:12pt;margin:12px 0 6px;break-after:avoid}
 p{margin:5px 0;overflow-wrap:anywhere}
 .wa-activity{break-inside:avoid;margin:10px 0}
 .wa-heading{display:flex;justify-content:space-between;gap:12px}
 .wa-track{height:8px;background:#e5ecea;margin:4px 0;border-radius:4px;overflow:hidden}
 .wa-track>div{height:100%;background:#087661}
 .wa-panel{break-after:page;break-inside:avoid}
 .paper-map{position:relative;height:119mm;width:258mm;margin:auto;overflow:hidden;background:#eee}
 .leaflet-pane,.leaflet-tile,.leaflet-zoom-box,.leaflet-pane>svg{position:absolute;top:0;left:0}
 .leaflet-tile{visibility:hidden}.leaflet-tile-loaded{visibility:visible}
 .leaflet-tile-pane{z-index:200}.leaflet-overlay-pane{z-index:400}
 .leaflet-control-container{display:none}
 table{border-collapse:collapse;table-layout:fixed;width:100%;font-size:8.5pt;margin-bottom:12px}
 th,td{border:1px solid #adc3be;padding:5px;overflow-wrap:anywhere;text-align:left;vertical-align:top}
 th,.wa-total{background:#e1f1ed;font-weight:bold}thead{display:table-header-group}
 tr{break-inside:avoid}
 a{color:inherit;text-decoration:none}
 `;
			doc.head.appendChild(style);
			const add = (parent, tag, text) => {
				const el = doc.createElement(tag);
				el.textContent = text;
				parent.appendChild(el);
				return el;
			};
			add(doc.body, "h1", "Work & Resource Analysis");
			add(doc.body, "p", summary + " - " + new Date().toLocaleDateString());
			const copy = root[0].cloneNode(true);
			doc.body.appendChild(copy);
			const panel = copy.querySelector(".wa-panel");
			panel.replaceChildren();
			add(panel, "h4", "Worked portions · all filtered dates");
			const box = add(panel, "div", "");
			box.className = "paper-map";
			const L = window.L;
			if (L?.map) {
				let base;
				map?.eachLayer((layer) => {
					if (layer instanceof L.TileLayer) base = layer;
				});
				const street = base?._url?.includes("openstreetmap");
				const source = street ? "© OpenStreetMap contributors" : "Esri World Imagery";
				paperMap = L.map(box, {
					zoomControl: false,
					attributionControl: false,
					zoomAnimation: false,
					fadeAnimation: false,
					markerZoomAnimation: false,
					zoomSnap: 0.25,
				});
				const bounds = L.latLngBounds([]);
				function shape(geo, color, fillOpacity) {
					const layer = L.geoJSON(geo, {
						interactive: false,
						style: { color, weight: 2, fillOpacity },
					}).addTo(paperMap);
					bounds.extend(layer.getBounds());
				}
				for (const geo of Object.values(data.plots)) shape(geo, "#164ccc", 0);
				for (const row of data.rows)
					if (row.geometry)
						shape(row.geometry, colors[row.review_status] || "#777", 0.38);
				for (const geo of data.overlaps) shape(geo, "#913fd9", 0.55);
				if (bounds.isValid()) {
					paperMap.fitBounds(bounds, { padding: [18, 18], maxZoom: 23 });
					const legend = add(panel, "p", "");
					for (const [label, color] of Object.entries({
						"Plot boundary": "#164ccc",
						...colors,
						"Repeated coverage": "#913fd9",
					})) {
						add(legend, "span", label).style.cssText =
							"border-left:6px solid " +
							color +
							";padding-left:4px;margin-right:12px";
					}
					let failed = false;
					const tiles = L.tileLayer(
						base?._url ||
							"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
						{ maxZoom: 23, maxNativeZoom: 19 }
					);
					await new Promise((resolve) => {
						const timeout = setTimeout(() => {
							failed = true;
							resolve();
						}, 12000);
						tiles
							.on("tileerror", () => (failed = true))
							.once("load", () => {
								clearTimeout(timeout);
								resolve();
							})
							.addTo(paperMap);
					});
					add(
						panel,
						"p",
						source + (failed ? " ? Some background tiles were unavailable." : "")
					);
				} else box.textContent = "No valid geometry available.";
			} else box.textContent = "Map library unavailable.";
			await Promise.allSettled(
				Array.from(doc.images, (img) => (img.complete ? img.decode() : Promise.resolve()))
			);
			frame.contentWindow.addEventListener("afterprint", cleanup, { once: true });
			frame.contentWindow.focus();
			frame.contentWindow.print();
			setTimeout(() => {
				if (frame.isConnected) cleanup();
			}, 120000);
		} catch (error) {
			cleanup();
			console.error(error);
			frappe.msgprint(__("Print preparation failed. Reload the report and try again."));
		}
	}
	function draw(panel, d, L) {
		const toolbar = $("<div class='wa-controls'>").appendTo(panel);
		const box = $("<div class='wa-map'>").appendTo(panel)[0];
		const tile = (url, attribution, maxNativeZoom) =>
			L.tileLayer(url, { attribution, maxNativeZoom, maxZoom: 23 });
		const satellite = tile(
			"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
			"Esri World Imagery",
			19
		);
		const street = tile(
			"https://tile.openstreetmap.org/{z}/{x}/{y}.png",
			"© OpenStreetMap contributors",
			19
		);
		map = L.map(box, { layers: [satellite], scrollWheelZoom: false }).setView([1, 32], 7);
		map.on("popupopen", ({ popup }) => {
			const link = popup.getElement()?.querySelector(".wa-open-report");
			if (link) link.onclick = () => onNavigate();
		});
		const layers = {},
			bounds = L.latLngBounds([]);
		for (const label of ["Plot boundaries", ...Object.keys(colors), "Repeated coverage"])
			layers[label] = L.layerGroup().addTo(map);
		for (const [pid, geo] of Object.entries(d.plots)) {
			const outline = L.geoJSON(geo, { style: { color: "#164ccc", weight: 3, fill: false } })
				.bindTooltip(esc(pid))
				.addTo(layers["Plot boundaries"]);
			bounds.extend(outline.getBounds());
		}
		const events = d.rows
			.filter((r) => r.geometry && colors[r.review_status])
			.map((r) => {
				const layer = L.geoJSON(r.geometry, {
					style: { color: colors[r.review_status], weight: 2, fillOpacity: 0.38 },
				}).bindPopup(
					"<b>" +
						esc(r.activity) +
						"</b><br>" +
						[
							r.plot_label,
							r.work_date,
							fmt(r.mapped_area_ha) + " ha",
							r.review_status,
							...r.resources,
						]
							.map(esc)
							.join(" · ") +
						"<br><a class='wa-open-report' href='" +
						esc(frappe.utils.get_form_link("Reported Work", r.name)) +
						"'>Open report</a>"
				);
				if (!d.plots[r.plot]) bounds.extend(layer.getBounds());
				return { layer, r };
			});
		L.control.layers({ Satellite: satellite, Street: street }, layers).addTo(map);
		const fit = () => {
			map.invalidateSize();
			if (bounds.isValid()) map.fitBounds(bounds, { padding: [20, 20] });
		};
		fit();
		const button = (s, fn) =>
			$("<button class='btn btn-default btn-sm'>").text(s).on("click", fn).appendTo(toolbar);
		button("Fit plots", fit);
		button("Fullscreen", () =>
			document.fullscreenElement ? document.exitFullscreen() : panel[0].requestFullscreen()
		);
		const dates = [...new Set(d.rows.map((r) => r.work_date))];
		const slider = $('<input type="range" aria-label="Map through work date" min="0">')
			.attr("max", dates.length - 1)
			.val(dates.length - 1)
			.appendTo(toolbar);
		const label = $("<span>").appendTo(toolbar);
		function show() {
			const date = dates[+slider.val()];
			label.text("Map through " + date);
			for (const status of Object.keys(colors)) layers[status].clearLayers();
			for (const { layer, r } of events)
				if (r.work_date <= date) layer.addTo(layers[r.review_status]);
			layers["Repeated coverage"].clearLayers();
			if (date === dates.at(-1))
				for (const geo of d.overlaps)
					L.geoJSON(geo, {
						interactive: false,
						style: { color: "#913fd9", fillOpacity: 0.55 },
					}).addTo(layers["Repeated coverage"]);
		}
		slider.on("input", show);
		show();
		button("Replay", () => {
			clearInterval(timer);
			slider.val(0);
			show();
			timer = setInterval(() => {
				if (+slider.val() >= dates.length - 1 || !panel.is(":visible"))
					return clearInterval(timer);
				slider.val(+slider.val() + 1);
				show();
			}, 1000);
		});
		for (const [status, color] of Object.entries({
			...colors,
			"Repeated coverage (final date)": "#913fd9",
		}))
			$("<span>")
				.css("border-left", "5px solid " + color)
				.text(" " + status)
				.appendTo(toolbar);
	}
};
