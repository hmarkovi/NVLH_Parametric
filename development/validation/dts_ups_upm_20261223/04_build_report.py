"""Step 4: self-contained HTML report (plotly embedded once) for the Core/Atom heat-score analysis."""
from __future__ import annotations

import html
import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from scipy import stats

HERE = Path(__file__).resolve().parent
OUT = HERE / "DTS_heat_score_latent_dependencies_report.html"
TARGETS = {"Core": "CoreHeatScore", "Atom": "AtomHeatScore"}
COL = {"Core": "#d62728", "Atom": "#1f77b4"}
SCALE = "Turbo"

res = json.loads((HERE / "analysis_results.json").read_text())
summ = json.loads((HERE / "heat_scores_summary.json").read_text())
man = json.loads((HERE / "features_manifest.json").read_text())

df = pd.read_parquet(HERE / "features_session.parquet")
for c in ["U5_X", "U5_Y", "U2_X", "U2_Y", "U4_X", "U4_Y", "U5_R", "U2_R", "U4_R"]:
    df[c] = pd.to_numeric(df[c], errors="coerce")
pca = pd.read_parquet(HERE / "analysis_pca_scores.parquet").drop(columns=["Session"], errors="ignore")
df = df.join(pca)
matched = df["U5_SICC_V1_VCCATOM0"].notna()
dm = df[matched].copy()
uni = {t: pd.read_csv(HERE / f"analysis_univariate_{t}.csv") for t in TARGETS}
imp = {t: pd.read_csv(HERE / f"analysis_importance_{t}.csv") for t in TARGETS}
hot = {t: pd.read_csv(HERE / f"analysis_hot_vs_rest_{t}.csv") for t in TARGETS}

_first = [True]


def fig_html(fig: go.Figure, height: int = 460) -> str:
    fig.update_layout(height=height, margin=dict(l=55, r=25, t=50, b=50), template="plotly_white", font=dict(size=12))
    h = fig.to_html(full_html=False, include_plotlyjs=True if _first[0] else False, config={"responsive": True, "displaylogo": False})
    _first[0] = False
    return h


def short(s: str, n: int = 58) -> str:
    s = s.replace("UPM_0107_DPMH156P48ULVTINVD4_", "UPM:").replace("_MED_SORT_U1", "")
    s = s.replace("TPI_UPM::UPM_X_SCREEN_K_", "U2UPM:").replace("PP_SICC_HUB_V1_24A_", "")
    return s if len(s) <= n else s[: n - 1] + "…"


def table(d: pd.DataFrame, fmt: int = 3) -> str:
    return d.to_html(index=False, border=0, classes="tbl", float_format=lambda v: f"{v:.{fmt}f}", escape=True, na_rep="")


_tab_id = [0]


def tabs(content: dict[str, str]) -> str:
    _tab_id[0] += 1
    k = _tab_id[0]
    btn = "".join(f'<button class="tb{" on" if i == 0 else ""}" onclick="showTab({k},{i})">{html.escape(n)}</button>' for i, n in enumerate(content))
    body = "".join(f'<div class="tp tp{k}" style="display:{"block" if i == 0 else "none"}">{h}</div>' for i, h in enumerate(content.values()))
    return f'<div class="tabs" id="tabs{k}">{btn}</div>{body}'


def wafer_trace(g, xc, yc, vc, cmin, cmax, size=9, showscale=False, cbar=""):
    a = g.dropna(subset=[xc, yc, vc]).groupby([xc, yc])[vc].agg(["mean", "size"]).reset_index()
    return go.Scatter(x=a[xc], y=a[yc], mode="markers",
                      marker=dict(symbol="square", size=size, color=a["mean"], colorscale=SCALE, cmin=cmin, cmax=cmax,
                                  showscale=showscale, colorbar=dict(title=cbar, thickness=12) if showscale else None,
                                  line=dict(width=0)),
                      customdata=a["size"], hovertemplate="X=%{x} Y=%{y}<br>mean=%{marker.color:.1f}<br>n=%{customdata}<extra></extra>", showlegend=False)


def decile_fig(t: str, feat: str, d: pd.DataFrame, rho_txt: str) -> go.Figure:
    tcol = TARGETS[t]
    s = d[[feat, tcol]].dropna()
    s["bin"] = pd.qcut(s[feat].rank(method="first"), 10, labels=False)
    g = s.groupby("bin").agg(x=(feat, "median"), med=(tcol, "median"), q1=(tcol, lambda v: v.quantile(.25)), q3=(tcol, lambda v: v.quantile(.75)), n=(tcol, "size"))
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=g["x"], y=g["q3"], mode="lines", line=dict(width=0), showlegend=False, hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=g["x"], y=g["q1"], mode="lines", line=dict(width=0), fill="tonexty", fillcolor="rgba(120,120,120,.25)", name="IQR"))
    fig.add_trace(go.Scatter(x=g["x"], y=g["med"], mode="lines+markers", line=dict(color=COL[t], width=3), name="median score"))
    fig.update_layout(title=f"{short(feat, 70)}  ({rho_txt})", xaxis_title="decile median of feature", yaxis_title=tcol, yaxis_range=[0, 100])
    return fig


# --------------------------------------------------------------------------- sections
sections: list[tuple[str, str, str]] = []


def add(sid: str, title: str, body: str) -> None:
    sections.append((sid, title, body))


C, A = res["Core"], res["Atom"]
# coverage confound check (all vs store-matched sessions)
conf_all = {t: stats.spearmanr(df[f"{t}_N_instances"], df[TARGETS[t]], nan_policy="omit")[0] for t in TARGETS}
conf_m = {t: stats.spearmanr(dm[f"{t}_N_instances"], dm[TARGETS[t]], nan_policy="omit")[0] for t in TARGETS}


def best_of(R, g):
    return R["group_best"][g]


def ab(R, g):
    return R["ablation"][g]


# ---- 0 summary
def pct(x):
    return f"{100 * x:.0f}%"


sicc_g, upm_g = "SICC (U5 sort + class)", "UPM / UPS Vmin / Vmin"
nb_g, die_g, pos_g = "Neighbour dies U2/U4 (SICC, position)", "Other dies' own DTS peak (GT/SA/CCF)", "U5 wafer position"
mC, mA = C["models"]["Ridge (numeric + lots/program)"], A["models"]["Ridge (numeric + lots/program)"]

summary = f"""
<p>Two scores were built per unit session (one session = one <b>VISUAL_ID + Lot + Program</b>): <b>CoreHeatScore</b> and <b>AtomHeatScore</b>
(0-100). A session scores high only if its <i>hottest DTS reading</i> is high <b>and</b> the hottest core (atom) is hot <i>relative to its
neighbouring core (atom)</i>. The analysis searched for latent dependencies on a random third of the VISUAL_IDs
(<b>{C['n_train_units']}</b> units, discovery) and checked everything on the other two thirds (<b>{C['n_val_units']}</b> units, confirmation).
Only effects that appear in both parts with FDR&lt;5% and the same sign are called replicated.</p>
<ul class="find">
<li><b>SICC is not what makes these units hot.</b> The best SICC feature has |rho| = {abs(best_of(C, sicc_g)['rho_val']):.2f} for Core
(<code>{short(best_of(C, sicc_g)['feature'])}</code>, negative) and {abs(best_of(A, sicc_g)['rho_val']):.2f} for Atom; SICC alone explains
R&sup2;={ab(C, sicc_g)['r2_val_only']:.3f} (Core) / {ab(A, sicc_g)['r2_val_only']:.3f} (Atom) of the validation variance. For Atom the SICC contribution is
slightly larger and positive (top-decile atoms have a small but significant SICC excess), for Core it is nil.</li>
<li><b>The strongest and only strongly replicated dependency is Vmin / UPM.</b> {C['n_replicated']} of the Core and {A['n_replicated']} of the Atom
univariate relations replicate; for Core they are essentially all Vmin or UPM. Hot cores have a <i>higher</i> Vmin
(<code>UPS_Vmin_max_CR</code> rho={best_of(C, upm_g)['rho_val']:.2f} on validation, within-lot {best_of(C, upm_g)['rho_val_within_lot']:.2f}) and a
<i>lower</i> UPM leakage/dynamic metric (rho about -0.2 to -0.24 for the 0950-1200 mV UPM terms). UPM+Vmin alone give R&sup2;={ab(C, upm_g)['r2_val_only']:.3f} (Core) and
{ab(A, upm_g)['r2_val_only']:.3f} (Atom); removing them from the model costs most of its skill. Atom is led by <code>Vmin_max_AT</code> rho={best_of(A, upm_g)['rho_val']:.2f}.</li>
<li><b>U5 wafer location / lot: small but real.</b> U5 lot explains eta&sup2;={C['categorical_effects']['U5_LOT']['val']['eta2']:.3f} and U5 wafer
{C['categorical_effects']['U5_WAFERID']['val']['eta2']:.3f} of the rank variance of the Core score (Atom {A['categorical_effects']['U5_LOT']['val']['eta2']:.3f} / {A['categorical_effects']['U5_WAFERID']['val']['eta2']:.3f}); lot means learned on the discovery third predict the validation third
with out-of-sample R&sup2; of only {C['categorical_effects']['U5_LOT']['oos_r2']:.3f}. Position on the wafer: Core score is slightly higher toward low Y (rho={best_of(C, pos_g)['rho_val']:.2f}); Moran's I on
{C['moran']['n_wafers']} wafers is {C['moran']['mean_I']:.3f} (Fisher p={C['moran']['fisher_p']:.3f}, {pct(C['moran']['frac_p_lt_0.05'])} of wafers individually significant) - a weak spatial clustering for Core,
none for Atom (p={A['moran']['fisher_p']:.2f}).</li>
<li><b>Neighbouring dies U2 / U4: no replicated causal-looking signal.</b> Their SICC and (X, Y) features give R&sup2;={ab(C, nb_g)['r2_val_only']:.3f} alone and removing them does not hurt the model
(R&sup2; without = {ab(C, nb_g)['r2_val_without']:.3f} vs {mC['r2_val']:.3f} with everything). U2/U4 lot and wafer IDs show significant rank-variance effects
(e.g. U2 wafer eta&sup2;={C['categorical_effects']['U2_WAFERID']['val']['eta2']:.3f}), but the U5, U2 and U4 lots travel together (Cram&eacute;r's V U5-U2 {C['cramers_v']['U5_LOT vs U2_LOT']:.2f}, U5-U4 {C['cramers_v']['U5_LOT vs U4_LOT']:.2f}),
so these effects cannot be separated from the U5 lot, and their train-to-validation out-of-sample R&sup2; is about zero ({C['categorical_effects']['U2_LOT']['oos_r2']:.3f} U2 lot, {C['categorical_effects']['U4_LOT']['oos_r2']:.3f} U4 lot).</li>
<li><b>Do the other dies overheat too?</b> Weakly for Core: <code>CCF_Tmax</code> rho={C['other_die_temp_corr']['CCF_Tmax']['rho_val']:.2f}, <code>SA_Tmax</code> {C['other_die_temp_corr']['SA_Tmax']['rho_val']:.2f}, GT {C['other_die_temp_corr']['GT_Tmax']['rho_val']:.2f}
(R&sup2; alone {ab(C, die_g)['r2_val_only']:.3f}). For Atom, <code>SA_Tmax</code> is the only one (rho={A['other_die_temp_corr']['SA_Tmax']['rho_val']:.2f}, perm. importance {A['group_importance'][die_g]:.3f}).
This is consistent with a common package/thermal-interface effect rather than another die driving the U5 heat.</li>
<li><b>Predictability is modest.</b> Best model (ridge with numeric features and lot one-hots) reaches validation R&sup2;={mC['r2_val']:.2f} / AUC(top-10%)={mC['auc_top10_val']:.2f} for Core and
R&sup2;={mA['r2_val']:.2f} / AUC={mA['auc_top10_val']:.2f} for Atom. Gradient boosting over-fits (Atom train R&sup2;={A['models']['Gradient boosting (depth 3)']['r2_train']:.2f} vs validation {A['models']['Gradient boosting (depth 3)']['r2_val']:.2f}).
Most of the score variance is unexplained by the available parametrics.</li>
</ul>
<p class="warn"><b>Interpretation caution.</b> Vmin is measured at the same test insertion as the DTS values, so a hot unit having a higher Vmin may be a <i>consequence</i> of
the temperature (or both of a shared tester/thermal condition) rather than a pre-existing cause. UPM (sort) is a pre-class measurement and is the cleaner indicator of an intrinsic dependency.</p>
"""
add("summary", "1. Executive summary", summary)

# ---- 1b simple UPM evidence graph (Core)
upm_cols = [c for c in df.columns if c.startswith("UPM_") and "_COREBCSLICE" in c and c.endswith("_U1.U5")]
zu = dm[upm_cols].apply(pd.to_numeric, errors="coerce")
trm = (dm["Split"] == "train").to_numpy()
zu = (zu - zu[trm].mean()) / zu[trm].std()
dm["UPM_core_index"] = zu.mean(axis=1)
dd = dm.dropna(subset=["UPM_core_index", "Core_Tmax", "Core_Dsame_max", "CoreHeatScore"]).copy()
edges = np.quantile(dd.loc[dd["Split"] == "train", "UPM_core_index"], np.linspace(0, 1, 6))
edges[0], edges[-1] = -np.inf, np.inf
dd["q"] = pd.cut(dd["UPM_core_index"], edges, labels=False)
dd["hot"] = (dd["CoreHeatScore"] >= C["hot_threshold"]).astype(float) * 100
upm_rho = {m: stats.spearmanr(dd.loc[dd.Split == s, "UPM_core_index"], dd.loc[dd.Split == s, "CoreHeatScore"])[0] for m, s in (("train", "train"), ("val", "validation"))}
fu = make_subplots(rows=1, cols=3, subplot_titles=("Peak core DTS (Core_Tmax) [C]", "Delta: hottest core minus its neighbour core [C]", "Share of units in the hot top decile [%]"), horizontal_spacing=.08)
for sp, colr, nm in (("train", "#888", "discovery (1/3 of units)"), ("validation", COL["Core"], "confirmation (2/3 of units)")):
    g = dd[dd["Split"] == sp]
    for i, (v, _) in enumerate((("Core_Tmax", 0), ("Core_Dsame_max", 0), ("hot", 0)), 1):
        a = g.groupby("q")[v].agg(["mean", "std", "size"])
        f_se = 1.96 * a["std"] / np.sqrt(a["size"])
        fu.add_trace(go.Scatter(x=["Q1 (lowest UPM)", "Q2", "Q3", "Q4", "Q5 (highest UPM)"], y=a["mean"], error_y=dict(array=f_se), mode="lines+markers",
                                line=dict(color=colr, width=3), name=nm, showlegend=(i == 1)), row=1, col=i)
fu.update_xaxes(tickangle=-30)
fu.update_layout(legend=dict(orientation="h", y=-.3),
                 title=f"Core UPM quintile vs Core DTS peak and delta (Spearman rho of UPM index vs score: discovery {upm_rho['train']:+.2f}, confirmation {upm_rho['val']:+.2f})")
upm_body = (
    "<p>Each unit session is placed in one of five equal groups (quintiles) by its <b>core UPM index</b>: the average of the standardised UPM values of all "
    f"{len(upm_cols)} core-slice UPM measurements at U5 sort (0.65-1.2 V). Quintile edges come from the discovery units and are applied unchanged to the confirmation units. "
    "Dots are group means with 95% confidence bars. <b>Lower UPM goes with a hotter peak, a larger delta to the neighbouring core and a higher chance of being in the hot top decile</b>, "
    "and the same slope appears independently in both unit sets, which is why UPM is called a replicated dependency.</p>"
    + fig_html(fu, 420)
    + f"<p class='warn'>Reading the graph: this is an association. It does not prove that low UPM causes the overheating. Group sizes: "
      f"{', '.join(str(int(x)) for x in dd.groupby('q').size())} sessions per quintile (Q1 to Q5).</p>")
add("upm", "1b. Evidence: core UPM versus core DTS peak and delta", upm_body)

# ---- 2 definition + data caveats
nbr = pd.DataFrame({
    "Domain": ["CR0", "CR1", "CR2", "CR3", "AT0", "AT1", "AT2", "AT3"],
    "Position (assumed)": ["top-right", "bottom-right", "top-left", "bottom-left"] * 2,
    "Same-type neighbour (score)": ["CR1", "CR0", "CR3", "CR2", "AT1", "AT0", "AT3", "AT2"],
    "Cross-type neighbour (secondary)": ["AT0", "AT1", "AT2, AT0", "AT3, AT1", "CR2, CR0", "CR3, CR1", "CR2", "CR3"],
})
defn = f"""
<p><b>Per session.</b> For every test instance the highest DTS reading of each domain is taken. <code>Tmax</code> = highest reading over all instances of the four cores (atoms).
<code>Dsame</code> = for each instance the largest (hot domain - mean of its same-type edge neighbours), then the maximum over instances.</p>
<p><b>Score</b> = 100 &middot; sqrt(P(Tmax) &middot; P(Dsame_max)) with P the percentile of the value in the <i>discovery-third</i> distribution (mid-rank ECDF), separately for Core and Atom.
A session needs <i>both</i> a high peak temperature <i>and</i> a high delta to its neighbour to score high (geometric mean). The hot threshold used below is the discovery top decile
(Core &ge; {C['hot_threshold']:.1f}, Atom &ge; {A['hot_threshold']:.1f}).</p>
<p><b>Floorplan used</b> (read from the hand-drawn sketch, rotated by 90 degrees; <b>please confirm</b>): top row A2 Core2 A0 Core0, bottom row A3 Core3 A1 Core1; AT&lt;n&gt; &rarr; A&lt;n&gt;, CR&lt;n&gt; &rarr; Core&lt;n&gt;. Neighbours share an edge.</p>
{table(nbr)}
<h4>Data caveats</h4>
<ul>
<li>{summ['sessions']} sessions / {summ['units']} units in the merged dataset; {int(matched.sum())} ({pct(matched.mean())}) have a match in the weekly store (U2/U4/U5 lot, wafer, X, Y and SICC). The rest enter the score tables but not the analysis.</li>
<li>Train / validation split is by VISUAL_ID (seed {summ['seed']}): {summ['train_units']} train units, {summ['validation_units']} validation units. Any unit seen in several sessions stays on one side.</li>
<li>UPS and UPM values were attached to the DTS data by unit + lot + program; the core mapping to the UPS slots is a candidate mapping.</li>
<li>Test-instance count confound: the number of Core test instances per session correlates with the Core score at rho = {conf_all['Core']:.2f} over all sessions but {conf_m['Core']:.2f} within the store-matched sessions used in the models; it is excluded from all models.</li>
<li>Lot structure: only {man['unique_U5_lots']} U5 lots, {man['unique_U2_lots']} U2 lots and {man['unique_U4_lots']} U4 lots are present; U5, U2 and U4 lots are strongly associated, so lot-level conclusions have few independent groups.</li>
</ul>
"""
add("definition", "2. Score definition, floorplan and caveats", defn)

# ---- 3 distributions
figs = {}
for t, tcol in TARGETS.items():
    f = make_subplots(rows=1, cols=3, subplot_titles=(f"{tcol} distribution", f"{t}_Tmax vs delta to neighbour", f"{t}_Tmax by U5 lot"), column_widths=[.3, .4, .3])
    for sp, nm, colr in (("train", "discovery (1/3)", "#888"), ("validation", "confirmation (2/3)", COL[t])):
        v = df.loc[df["Split"] == sp, tcol].dropna()
        f.add_trace(go.Histogram(x=v, nbinsx=40, histnorm="probability density", name=nm, marker_color=colr, opacity=.6), row=1, col=1)
    s = df.dropna(subset=[f"{t}_Tmax", f"{t}_Dsame_max", tcol])
    f.add_trace(go.Scattergl(x=s[f"{t}_Tmax"], y=s[f"{t}_Dsame_max"], mode="markers", marker=dict(size=4, color=s[tcol], colorscale=SCALE, cmin=0, cmax=100, colorbar=dict(title="score", thickness=10, x=.69)),
                             showlegend=False, hovertemplate="Tmax=%{x}<br>delta=%{y}<extra></extra>"), row=1, col=2)
    for lot, g in dm.dropna(subset=[f"{t}_Tmax"]).groupby("U5_LOT"):
        if len(g) >= 20:
            f.add_trace(go.Box(y=g[f"{t}_Tmax"], name=lot, showlegend=False, marker_color=COL[t], boxpoints=False), row=1, col=3)
    f.update_xaxes(title_text="score", row=1, col=1); f.update_xaxes(title_text=f"{t}_Tmax [C]", row=1, col=2)
    f.update_yaxes(title_text="max delta to same-type neighbour [C]", row=1, col=2); f.update_layout(barmode="overlay", legend=dict(orientation="h", y=-.2))
    figs[t] = fig_html(f, 430)
add("dist", "3. Score distributions and components", tabs({"Core": figs["Core"], "Atom": figs["Atom"]}))

# ---- 4 wafer maps
body = ""
mp = {}
for t, tcol in TARGETS.items():
    cmin, cmax = float(dm[tcol].quantile(.05)), float(dm[tcol].quantile(.95))
    f = make_subplots(rows=1, cols=3, subplot_titles=("U5 (mean score per site, all wafers)", "U2 (score of the U5 in the same unit)", "U4 (score of the U5 in the same unit)"), horizontal_spacing=.06)
    for i, d in enumerate(("U5", "U2", "U4"), 1):
        f.add_trace(wafer_trace(dm, f"{d}_X", f"{d}_Y", tcol, cmin, cmax, size=9, showscale=(i == 3), cbar="mean score"), row=1, col=i)
        f.update_xaxes(title_text="X", row=1, col=i); f.update_yaxes(title_text="Y", scaleanchor=f"x{i if i > 1 else ''}", row=1, col=i)
    a1 = fig_html(f, 440)
    lots = [l for l, n in dm["U5_LOT"].value_counts().items() if n >= 40][:20]
    nc = 4
    nr = int(np.ceil(len(lots) / nc))
    f2 = make_subplots(rows=nr, cols=nc, subplot_titles=[f"U5 lot {l} (n={int((dm.U5_LOT == l).sum())})" for l in lots], horizontal_spacing=.04, vertical_spacing=.06)
    for i, l in enumerate(lots):
        f2.add_trace(wafer_trace(dm[dm.U5_LOT == l], "U5_X", "U5_Y", tcol, cmin, cmax, size=6, showscale=(i == 0), cbar="mean score"), row=i // nc + 1, col=i % nc + 1)
    f2.update_layout(title="U5 wafer map of the mean score per lot (all wafers of the lot overlaid)")
    a2 = fig_html(f2, 250 * nr + 60)
    # radial profile + per-lot / U2 / U4 rankings
    g = dm.dropna(subset=["U5_R", tcol]).copy()
    g["rb"] = pd.qcut(g["U5_R"], 8, labels=False, duplicates="drop")
    rp = g.groupby("rb").agg(r=("U5_R", "median"), m=(tcol, "mean"), se=(tcol, lambda v: v.std() / np.sqrt(len(v))))
    f3 = make_subplots(rows=1, cols=4, subplot_titles=("Radial profile (U5)", "Mean score by U5 lot", "Mean score by U2 lot", "Mean score by U4 lot"), column_widths=[.28, .24, .24, .24])
    f3.add_trace(go.Scatter(x=rp["r"], y=rp["m"], error_y=dict(array=1.96 * rp["se"]), mode="lines+markers", line=dict(color=COL[t]), showlegend=False), row=1, col=1)
    for i, key in enumerate(("U5_LOT", "U2_LOT", "U4_LOT"), 2):
        a = dm.groupby(key)[tcol].agg(["mean", "size", "std"]).query("size>=20").sort_values("mean")
        f3.add_trace(go.Bar(x=a["mean"], y=a.index, orientation="h", marker_color=COL[t], error_x=dict(array=1.96 * a["std"] / np.sqrt(a["size"])), customdata=a["size"],
                            hovertemplate="%{y}: %{x:.1f} (n=%{customdata})<extra></extra>", showlegend=False), row=1, col=i)
    f3.update_xaxes(title_text="radius", row=1, col=1); f3.update_yaxes(title_text="mean score", row=1, col=1)
    a3 = fig_html(f3, 470)
    # stats table
    cat = res[t]["categorical_effects"]
    ct = pd.DataFrame([{"variable": k, "groups(train/val)": f"{v.get('train', {}).get('n_groups', '')}/{v.get('val', {}).get('n_groups', '')}",
                        "eta2 train": v.get("train", {}).get("eta2", np.nan), "p train": v.get("train", {}).get("p", np.nan),
                        "eta2 val": v.get("val", {}).get("eta2", np.nan), "p val": v.get("val", {}).get("p", np.nan),
                        "out-of-sample R2": v["oos_r2"], "out-of-sample rho": v["oos_spearman"]} for k, v in cat.items()])
    mo = pd.read_csv(HERE / f"analysis_moran_{t}.csv").sort_values("p").head(8)
    mt = f"<p>Moran's I over {res[t]['moran']['n_wafers']} U5 wafers (neighbours within 2 sites): mean I = {res[t]['moran']['mean_I']:.3f}, Fisher combined p = {res[t]['moran']['fisher_p']:.3g}, wafers with p&lt;0.05: {pct(res[t]['moran']['frac_p_lt_0.05'])}.</p>"
    mp[t] = (f"<p>The first row shows where, on the wafer of each die type of the same unit, the units with a given score sit. U2/U4 maps are coloured by the <b>U5</b> score of the unit.</p>"
             f"{a1}{a2}{a3}<h4>Lot / wafer effects (discovery vs confirmation)</h4>{table(ct)}{mt}<h5>Wafers with the strongest clustering</h5>{table(mo)}")
add("maps", "4. Where do the hot units come from? (wafer maps, lots)", tabs({"Core": mp["Core"], "Atom": mp["Atom"]}))

# ---- 5 PCA
pc = {}
for t, tcol in TARGETS.items():
    R = res[t]["pca"]
    f = make_subplots(rows=1, cols=3, subplot_titles=("Scree (discovery fit)", "PC1 vs PC2 coloured by score", "PC3 vs PC5 coloured by score"), column_widths=[.25, .4, .35])
    f.add_trace(go.Bar(x=list(range(1, 16)), y=R["explained"], marker_color="#999", name="explained"), row=1, col=1)
    f.add_trace(go.Scatter(x=list(range(1, 16)), y=np.cumsum(R["explained"]), mode="lines+markers", name="cumulative", line=dict(color=COL[t])), row=1, col=1)
    p = df.dropna(subset=[f"{t}_PC1", tcol])
    for sp, sym in (("train", "circle"), ("validation", "diamond")):
        q = p[p["Split"] == sp]
        f.add_trace(go.Scattergl(x=q[f"{t}_PC1"], y=q[f"{t}_PC2"], mode="markers", marker=dict(size=5, symbol=sym, color=q[tcol], colorscale=SCALE, cmin=0, cmax=100, colorbar=dict(title="score", thickness=10, x=.65) if sp == "train" else None, showscale=(sp == "train")),
                                 name=f"{sp}", hovertemplate="PC1=%{x:.1f} PC2=%{y:.1f}<extra></extra>"), row=1, col=2)
        f.add_trace(go.Scattergl(x=q[f"{t}_PC3"], y=q[f"{t}_PC5"], mode="markers", marker=dict(size=5, symbol=sym, color=q[tcol], colorscale=SCALE, cmin=0, cmax=100, showscale=False),
                                 name=f"{sp}", showlegend=False), row=1, col=3)
    f.update_xaxes(title_text="PC1", row=1, col=2); f.update_yaxes(title_text="PC2", row=1, col=2); f.update_xaxes(title_text="PC3", row=1, col=3); f.update_yaxes(title_text="PC5", row=1, col=3)
    f.update_xaxes(title_text="component", row=1, col=1); f.update_layout(legend=dict(orientation="h", y=-.2))
    ps = pd.DataFrame(R["pc_vs_score"]).rename(columns={"rho_train": "rho with score (train)", "rho_val": "rho with score (validation)"})
    ld = pd.DataFrame([{"PC": k, "top loadings": "; ".join(f"{short(x['feature'], 48)} ({x['loading']:+.2f})" for x in v[:5])} for k, v in R["loadings"].items()])
    pc[t] = (f"<p>Numeric features (SICC, UPM/Vmin, neighbour-die SICC/position, other-die DTS peaks; {res['n_features']} columns) were standardised and projected with a PCA <b>fitted on the discovery units only</b>; "
             f"validation units are projected onto the same axes. First 10 components keep {pct(R['cum_explained_10'])} of the variance "
             f"(validation reconstruction with 2/5/10 PCs: {', '.join(pct(v) for v in R['val_recon_cum'])}). Rows within a column of dots are sessions, diamonds are validation units.</p>"
             f"{fig_html(f, 440)}<h5>PC vs score</h5>{table(ps)}<h5>Loadings</h5>{table(ld)}"
             "<p>PC1 and PC2 (together about 60% of the variance) are SICC/UPM axes in which all rails move together (a leakage / process-corner mode); they show no clean separation of hot units "
             "(|rho| with the score &le; 0.2). The component with the strongest relation to the score is PC5 (rho about -0.2 on validation for both Core and Atom), i.e. the score is related to a minor direction of the feature space, not to the dominant SICC variation.</p>")
add("pca", "5. PCA of the multivariate feature space", tabs({"Core": pc["Core"], "Atom": pc["Atom"]}))

# ---- 6 trends (deciles) of the best features per group
tr = {}
for t in TARGETS:
    u = uni[t].copy()
    pick = []
    for g in (upm_g, sicc_g, die_g, nb_g, pos_g):
        r = u[u.group == g].head(1)
        if len(r):
            pick.append(r.iloc[0])
    dv = dm[dm["Split"] == "validation"]
    parts = ""
    for r in pick:
        parts += fig_html(decile_fig(t, r["feature"], dv, f"{r['group']}, rho_val={r['rho_val']:+.2f}, q={r['q_val']:.2g}"), 330)
    top = u.head(15)[["feature", "group", "rho_train", "rho_val", "rho_val_within_lot", "q_val", "replicated"]].copy()
    top["feature"] = top["feature"].map(lambda s: short(s, 70))
    tr[t] = f"<p>Median and inter-quartile band of the {TARGETS[t]} per decile of the feature (confirmation units). One panel per feature group (best feature of each group).</p>{parts}<h5>Top univariate relations (ranked by |rho| on validation)</h5>{table(top)}"
add("trends", "6. Trends: score versus the best feature of every group", tabs({"Core": tr["Core"], "Atom": tr["Atom"]}))

# ---- 7 models
md = {}
for t in TARGETS:
    R = res[t]
    names = list(R["models"])
    f = make_subplots(rows=1, cols=3, subplot_titles=("R2 train vs validation", "AUC top-10% (validation)", "Feature group: alone vs removed (ridge, validation R2)"), column_widths=[.3, .25, .45])
    f.add_trace(go.Bar(x=names, y=[R["models"][n]["r2_train"] for n in names], name="train (discovery)", marker_color="#888"), row=1, col=1)
    f.add_trace(go.Bar(x=names, y=[R["models"][n]["r2_val"] for n in names], name="validation", marker_color=COL[t]), row=1, col=1)
    f.add_trace(go.Bar(x=names, y=[R["models"][n]["auc_top10_val"] for n in names], marker_color=COL[t], showlegend=False), row=1, col=2)
    gl = [g for g in R["ablation"] if g != "Lots + program only (one-hot)"] + ["Lots + program only (one-hot)"]
    f.add_trace(go.Bar(y=gl, x=[R["ablation"][g]["r2_val_only"] for g in gl], orientation="h", name="group alone", marker_color="#2ca02c"), row=1, col=3)
    f.add_trace(go.Bar(y=gl, x=[R["ablation"][g]["r2_val_without"] if R["ablation"][g]["r2_val_without"] is not None else np.nan for g in gl], orientation="h", name="all except group", marker_color="#ff7f0e"), row=1, col=3)
    f.update_xaxes(tickangle=-25, row=1, col=1); f.update_xaxes(tickangle=-25, row=1, col=2); f.update_yaxes(range=[.5, 1], row=1, col=2)
    f.update_layout(barmode="group", legend=dict(orientation="h", y=-.35))
    gi = pd.Series(R["group_importance"]).sort_values()
    f2 = go.Figure(go.Bar(x=gi.values, y=gi.index, orientation="h", marker_color=COL[t]))
    f2.update_layout(title="Boosting model: validation R2 lost when a whole group is shuffled", xaxis_title="R2 drop")
    top = imp[t].head(15).copy()
    top["feature"] = top["feature"].map(lambda s: short(s, 70))
    mdl = pd.DataFrame(R["models"]).T.reset_index().rename(columns={"index": "model"})
    md[t] = (f"{fig_html(f, 460)}{fig_html(f2, 320)}<h5>Models</h5>{table(mdl)}<h5>Top permutation importances (boosting, validation)</h5>{table(top)}"
             "<p>Ridge uses all numeric features; ridge with lots adds one-hot U5/U2/U4 lots and program. Boosting is a depth-3 numpy implementation with the number of rounds chosen on an internal hold-out of the discovery units. The ablation is a ridge refit with only / without the group.</p>")
add("models", "7. Multivariate models, discovery to confirmation", tabs({"Core": md["Core"], "Atom": md["Atom"]}))

# ---- 8 hot vs rest
hr = {}
for t, tcol in TARGETS.items():
    thr = res[t]["hot_threshold"]
    dv = dm[(dm["Split"] == "validation") & dm[tcol].notna()].copy()
    dv["state"] = np.where(dv[tcol] >= thr, "hot (top decile)", "rest")
    top = hot[t].head(6)
    f = make_subplots(rows=1, cols=len(top), subplot_titles=[short(s, 28) for s in top["feature"]])
    for i, feat in enumerate(top["feature"], 1):
        for st, colr in (("rest", "#999"), ("hot (top decile)", COL[t])):
            v = dv.loc[dv.state == st, feat].dropna()
            f.add_trace(go.Box(y=v, name=st, marker_color=colr, showlegend=(i == 1), boxpoints=False), row=1, col=i)
    t2 = hot[t].head(20).copy()
    t2["feature"] = t2["feature"].map(lambda s: short(s, 70))
    hr[t] = f"<p>Hot = score &ge; {thr:.1f} (discovery top decile), compared with the rest on the confirmation units (Mann-Whitney, rank-biserial effect, BH-FDR).</p>{fig_html(f, 400)}{table(t2)}"
add("hot", "8. What distinguishes the hottest units?", tabs({"Core": hr["Core"], "Atom": hr["Atom"]}))

# ---- 9 neighbouring dies' own temperature
nd = {}
for t, tcol in TARGETS.items():
    f = make_subplots(rows=1, cols=3, subplot_titles=[f"{c} vs {tcol}" for c in ("GT_Tmax", "SA_Tmax", "CCF_Tmax")])
    for i, c in enumerate(("GT_Tmax", "SA_Tmax", "CCF_Tmax"), 1):
        s = dm[[c, tcol]].dropna()
        s["b"] = pd.qcut(s[c].rank(method="first"), 12, labels=False)
        g = s.groupby("b").agg(x=(c, "median"), m=(tcol, "mean"), se=(tcol, lambda v: v.std() / np.sqrt(len(v))))
        f.add_trace(go.Scattergl(x=s[c], y=s[tcol], mode="markers", marker=dict(size=3, color="rgba(150,150,150,.35)"), showlegend=False), row=1, col=i)
        f.add_trace(go.Scatter(x=g["x"], y=g["m"], error_y=dict(array=1.96 * g["se"]), mode="lines+markers", line=dict(color=COL[t], width=3), showlegend=False), row=1, col=i)
        r = res[t]["other_die_temp_corr"][c]
        f.update_xaxes(title_text=f"{c} [C]  rho val={r['rho_val']:+.2f}", row=1, col=i)
    nd[t] = fig_html(f, 420)
add("dies", "9. Do the other dies of the package also run hot? (GT, SA, CCF peak DTS)", tabs({"Core": nd["Core"], "Atom": nd["Atom"]}))

# ---- 10 top hot units
tt = {}
for t, tcol in TARGETS.items():
    cols = ["VISUAL_ID", "Lot", tcol, f"{t}_Tmax", f"{t}_Dsame_max", f"{t}_Tmax_domain", "U5_LOT", "U5_WAFER", "U5_X", "U5_Y", "U2_LOT", "U2_WAFER", "U4_LOT", "U4_WAFER", "Split"]
    x = df.sort_values(tcol, ascending=False).head(25)[cols]
    tt[t] = table(x, 1)
add("units", "10. Top 25 hottest sessions", tabs({"Core": tt["Core"], "Atom": tt["Atom"]}))

# --------------------------------------------------------------------------- assemble
nav = "".join(f'<a href="#{s}">{html.escape(t)}</a>' for s, t, _ in sections)
parts = "".join(f'<section id="{s}"><h2>{html.escape(t)}</h2>{b}</section>' for s, t, b in sections)
css = """
body{font-family:Segoe UI,Arial,sans-serif;margin:0;color:#222;background:#f6f7f9}
header{background:#1b2a41;color:#fff;padding:18px 32px}
header h1{margin:0;font-size:22px} header p{margin:4px 0 0;font-size:13px;opacity:.8}
nav{position:sticky;top:0;background:#fff;border-bottom:1px solid #ddd;padding:8px 32px;z-index:5;display:flex;flex-wrap:wrap;gap:14px;font-size:13px}
nav a{color:#1b2a41;text-decoration:none} nav a:hover{text-decoration:underline}
section{background:#fff;margin:18px 32px;padding:16px 24px;border-radius:6px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
h2{margin-top:0;font-size:18px;border-bottom:2px solid #1b2a41;padding-bottom:6px} h4,h5{margin:16px 0 6px}
.tbl{border-collapse:collapse;font-size:12px;margin:6px 0 12px} .tbl th{background:#eef1f5;text-align:left;padding:4px 8px} .tbl td{padding:3px 8px;border-top:1px solid #eee}
.tabs{margin:6px 0 10px} .tb{border:1px solid #1b2a41;background:#fff;padding:5px 16px;cursor:pointer;font-size:13px} .tb.on{background:#1b2a41;color:#fff}
.find li{margin-bottom:8px;line-height:1.45} .warn{background:#fff7e0;border-left:4px solid #e6a700;padding:8px 12px}
code{background:#f0f0f0;padding:0 3px;border-radius:3px;font-size:12px}
"""
js = """
function showTab(k,i){
  var bs=document.getElementById('tabs'+k).getElementsByClassName('tb');
  var ps=document.getElementsByClassName('tp'+k);
  for(var j=0;j<ps.length;j++){ps[j].style.display=(j==i)?'block':'none';bs[j].className='tb'+(j==i?' on':'');}
  setTimeout(function(){var g=ps[i].getElementsByClassName('plotly-graph-div');for(var j=0;j<g.length;j++){Plotly.Plots.resize(g[j]);}},50);
}
"""
page = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>DTS heat-score latent dependencies</title><style>{css}</style></head><body>"
        f"<header><h1>Core / Atom overheating and DTS delta: latent parametric dependencies</h1>"
        f"<p>Dataset 2026_52 DTS + UPS + UPM merged; discovery on 1/3 of VISUAL_IDs, confirmation on 2/3; {summ['sessions']} sessions, {summ['units']} units.</p></header>"
        f"<nav>{nav}</nav>{parts}<script>{js}</script></body></html>")
OUT.write_text(page, encoding="utf-8")
print(OUT, f"{OUT.stat().st_size / 1e6:.1f} MB")
