"""Step 3: latent-dependency analysis of the Core/Atom heat scores.

Discovery on the TRAIN third of VISUAL_IDs, confirmation on the remaining two thirds.
Only numpy/scipy/pandas are used (scikit-learn cannot be installed here).

Outputs: analysis_results.json, analysis_predictions.parquet, analysis_pca_scores.parquet
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

HERE = Path(__file__).resolve().parent
RNG = np.random.default_rng(20261223)
TARGETS = {"Core": "CoreHeatScore", "Atom": "AtomHeatScore"}
CAT_COLS = ["U5_LOT", "U5_WAFERID", "U2_LOT", "U2_WAFERID", "U4_LOT", "U4_WAFERID", "Program Name"]
DIE_TEMP = ["GT_Tmax", "SA_Tmax", "CCF_Tmax"]


# ------------------------------------------------------------------ helpers
def fdr_bh(p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, float)
    n = len(p)
    order = np.argsort(p)
    ranked = p[order] * n / (np.arange(n) + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.minimum(ranked, 1)
    return out


def r2(y, p) -> float:
    y, p = np.asarray(y, float), np.asarray(p, float)
    return float(1 - ((y - p) ** 2).sum() / ((y - y.mean()) ** 2).sum())


def auc(y01, s) -> float:
    y01 = np.asarray(y01).astype(bool)
    if y01.sum() == 0 or (~y01).sum() == 0:
        return float("nan")
    r = stats.rankdata(s)
    return float((r[y01].sum() - y01.sum() * (y01.sum() + 1) / 2) / (y01.sum() * (~y01).sum()))


def group_of(col: str) -> str | None:
    if col.startswith(("U5_SICC", "CLS_SICC")):
        return "SICC (U5 sort + class)"
    if col.startswith(("UPM_", "TPI_UPM::")) or col.startswith(("UPS_Vmin", "Vmin_")):
        return "UPM / UPS Vmin / Vmin"
    if col in ("U5_X", "U5_Y", "U5_R"):
        return "U5 wafer position"
    if col.startswith(("U2_SICC", "U4_SICC")) or col in ("U2_X", "U2_Y", "U2_R", "U4_X", "U4_Y", "U4_R"):
        return "Neighbour dies U2/U4 (SICC, position)"
    if col in DIE_TEMP:
        return "Other dies' own DTS peak (GT/SA/CCF)"
    return None


# ------------------------------------------------------------------ tiny gradient boosting
class GBM:
    def __init__(self, n_rounds=300, lr=0.05, depth=3, bins=16, min_leaf=15, subsample=0.8, seed=1):
        self.n_rounds, self.lr, self.depth, self.bins, self.min_leaf, self.subsample = n_rounds, lr, depth, bins, min_leaf, subsample
        self.rng = np.random.default_rng(seed)

    def _bin(self, X):
        return np.stack([np.searchsorted(self.edges[j], X[:, j], side="right") for j in range(X.shape[1])], axis=1).astype(np.int16)

    def _build(self, Xb, g, idx, depth):
        n = len(idx)
        if depth == 0 or n < 2 * self.min_leaf:
            return ("leaf", g[idx].mean())
        best = (0.0, None, None)
        gs = g[idx]
        tot = gs.sum()
        base = tot * tot / n
        for j in range(Xb.shape[1]):
            b = Xb[idx, j]
            cnt = np.bincount(b, minlength=self.bins)
            sm = np.bincount(b, weights=gs, minlength=self.bins)
            cl, sl = np.cumsum(cnt)[:-1], np.cumsum(sm)[:-1]
            cr, sr = n - cl, tot - sl
            ok = (cl >= self.min_leaf) & (cr >= self.min_leaf)
            if not ok.any():
                continue
            gain = np.where(ok, sl ** 2 / np.maximum(cl, 1) + sr ** 2 / np.maximum(cr, 1) - base, -1)
            k = int(np.argmax(gain))
            if gain[k] > best[0]:
                best = (float(gain[k]), j, k)
        if best[1] is None:
            return ("leaf", gs.mean())
        _, j, k = best
        m = Xb[idx, j] <= k
        return ("split", j, k, self._build(Xb, g, idx[m], depth - 1), self._build(Xb, g, idx[~m], depth - 1))

    @staticmethod
    def _predict_tree(t, Xb):
        out = np.empty(len(Xb))
        def rec(node, rows):
            if node[0] == "leaf":
                out[rows] = node[1]
                return
            _, j, k, left, right = node
            m = Xb[rows, j] <= k
            rec(left, rows[m])
            rec(right, rows[~m])
        rec(t, np.arange(len(Xb)))
        return out

    def fit(self, X, y):
        qs = np.linspace(0, 1, self.bins + 1)[1:-1]
        self.edges = [np.unique(np.quantile(X[:, j], qs)) for j in range(X.shape[1])]
        Xb = self._bin(X)
        self.base = float(y.mean())
        pred = np.full(len(y), self.base)
        self.trees = []
        for _ in range(self.n_rounds):
            g = y - pred
            idx = self.rng.choice(len(y), int(len(y) * self.subsample), replace=False)
            t = self._build(Xb, g, idx, self.depth)
            self.trees.append(t)
            pred += self.lr * self._predict_tree(t, Xb)
        return self

    def predict(self, X, n_rounds=None):
        Xb = self._bin(X)
        p = np.full(len(X), self.base)
        for t in self.trees[: n_rounds or len(self.trees)]:
            p += self.lr * self._predict_tree(t, Xb)
        return p

    def staged_r2(self, X, y):
        Xb = self._bin(X)
        p = np.full(len(X), self.base)
        out = []
        for t in self.trees:
            p += self.lr * self._predict_tree(t, Xb)
            out.append(r2(y, p))
        return out


def ridge_fit(X, y, lam):
    mu = y.mean()
    A = X.T @ X + lam * np.eye(X.shape[1])
    w = np.linalg.solve(A, X.T @ (y - mu))
    return w, mu


def ridge_cv(X, y, groups, lams=(1, 3, 10, 30, 100, 300, 1000, 3000), k=5):
    ids = np.unique(groups)
    folds = RNG.permutation(len(ids)) % k
    fold_of = dict(zip(ids, folds))
    f = np.array([fold_of[g] for g in groups])
    best = (None, -9)
    for lam in lams:
        sc = []
        for i in range(k):
            tr, te = f != i, f == i
            w, mu = ridge_fit(X[tr], y[tr], lam)
            sc.append(r2(y[te], X[te] @ w + mu))
        if np.mean(sc) > best[1]:
            best = (lam, float(np.mean(sc)))
    return best


# ------------------------------------------------------------------ main
def main() -> None:
    df = pd.read_parquet(HERE / "features_session.parquet")
    df["Session"] = df["VISUAL_ID"] + "|" + df["Lot"] + "|" + df["Program Name"]
    num_cols = [c for c in df.columns if group_of(c) and pd.api.types.is_numeric_dtype(df[c])]
    # drop features with >35% missing among store-matched rows and constant columns
    matched = df["U5_SICC_V1_VCCATOM0"].notna()
    keep = []
    for c in num_cols:
        if df.loc[matched, c].notna().mean() >= 0.65 and df.loc[matched, c].nunique() > 3:
            keep.append(c)
    num_cols = keep
    groups = {c: group_of(c) for c in num_cols}

    res: dict = {"n_sessions": int(len(df)), "n_store_matched": int(matched.sum()), "n_features": len(num_cols),
                 "feature_groups": {g: sum(1 for v in groups.values() if v == g) for g in sorted(set(groups.values()))}}
    preds = df[["VISUAL_ID", "Lot", "Program Name", "Split"]].copy()
    pca_scores = {}

    for tname, tcol in TARGETS.items():
        d = df[matched & df[tcol].notna()].copy()
        tr = (d["Split"] == "train").to_numpy()
        va = ~tr
        y = d[tcol].to_numpy(float)
        thr = np.quantile(y[tr], 0.9)
        hot = (y >= thr).astype(int)
        R: dict = {"n_train": int(tr.sum()), "n_val": int(va.sum()), "n_train_units": int(d.loc[tr, "VISUAL_ID"].nunique()),
                   "n_val_units": int(d.loc[va, "VISUAL_ID"].nunique()), "hot_threshold": float(thr),
                   "hot_rate_train": float(hot[tr].mean()), "hot_rate_val": float(hot[va].mean())}

        X = d[num_cols].to_numpy(float)
        med = np.nanmedian(X[tr], axis=0)
        Xi = np.where(np.isnan(X), med, X)
        mu, sd = Xi[tr].mean(0), Xi[tr].std(0)
        sd[sd == 0] = 1
        Z = (Xi - mu) / sd

        # --- 1. univariate Spearman, discovery vs confirmation
        rows = []
        for j, c in enumerate(num_cols):
            xt, xv = X[tr, j], X[va, j]
            mt, mv = ~np.isnan(xt), ~np.isnan(xv)
            rt = stats.spearmanr(xt[mt], y[tr][mt])
            rv = stats.spearmanr(xv[mv], y[va][mv])
            # within-lot (U5 lot demeaned) correlation on validation
            lot = d["U5_LOT"].to_numpy()
            def demean(v, mask, lots):
                s = pd.Series(v[mask]).groupby(lots[mask]).transform(lambda a: a - a.mean())
                return s.to_numpy()
            try:
                wl = stats.spearmanr(demean(xv, mv, lot[va]), demean(y[va], mv, lot[va]))[0]
            except Exception:
                wl = np.nan
            rows.append((c, groups[c], rt[0], rt[1], rv[0], rv[1], wl))
        uni = pd.DataFrame(rows, columns=["feature", "group", "rho_train", "p_train", "rho_val", "p_val", "rho_val_within_lot"])
        uni["q_train"] = fdr_bh(uni["p_train"].fillna(1).to_numpy())
        uni["q_val"] = fdr_bh(uni["p_val"].fillna(1).to_numpy())
        uni["replicated"] = (uni["q_train"] < 0.05) & (uni["q_val"] < 0.05) & (np.sign(uni["rho_train"]) == np.sign(uni["rho_val"]))
        uni = uni.reindex(uni["rho_val"].abs().sort_values(ascending=False).index)
        uni.to_csv(HERE / f"analysis_univariate_{tname}.csv", index=False)
        R["univariate_top"] = uni.head(25).round(4).to_dict("records")
        R["n_replicated"] = int(uni["replicated"].sum())
        R["group_best"] = {g: uni[uni.group == g].head(1).round(4).to_dict("records")[0] for g in uni.group.unique()}

        # --- 2. categorical / lot / wafer effects
        cat = {}
        for c in CAT_COLS:
            if c not in d:
                continue
            out = {}
            for nm, m in (("train", tr), ("val", va)):
                s = d.loc[m, [c, tcol]].dropna()
                s = s[s.groupby(c)[tcol].transform("size") >= 5]
                gs = [v[tcol].to_numpy() for _, v in s.groupby(c)]
                if len(gs) > 1:
                    H, p = stats.kruskal(*gs)
                    out[nm] = {"eta2": float(max((H - len(gs) + 1) / (len(s) - len(gs)), 0)), "p": float(p), "n_groups": len(gs)}
            # out-of-sample R2 of shrunken group means (train -> val)
            gm = d.loc[tr].groupby(c)[tcol].agg(["sum", "count"])
            k = 5.0
            gmean = y[tr].mean()
            enc = (gm["sum"] + k * gmean) / (gm["count"] + k)
            pv = d.loc[va, c].map(enc).fillna(gmean).to_numpy()
            out["oos_r2"] = r2(y[va], pv)
            out["oos_spearman"] = float(stats.spearmanr(pv, y[va])[0])
            cat[c] = out
        R["categorical_effects"] = cat
        R["cramers_v"] = {}
        for a, b in (("U5_LOT", "U2_LOT"), ("U5_LOT", "U4_LOT"), ("U2_LOT", "U4_LOT")):
            ct = pd.crosstab(d[a], d[b])
            chi2 = stats.chi2_contingency(ct)[0]
            R["cramers_v"][f"{a} vs {b}"] = float(np.sqrt(chi2 / (ct.values.sum() * (min(ct.shape) - 1))))

        # --- 3. PCA (fit on train only)
        U, S, Vt = np.linalg.svd(Z[tr], full_matrices=False)
        ev = S ** 2 / (S ** 2).sum()
        Pt, Pv = Z[tr] @ Vt.T, Z[va] @ Vt.T
        npc = 8
        R["pca"] = {"explained": ev[:15].round(4).tolist(), "cum_explained_10": float(ev[:10].sum()),
                    "pc_vs_score": [{"pc": i + 1, "rho_train": float(stats.spearmanr(Pt[:, i], y[tr])[0]),
                                     "rho_val": float(stats.spearmanr(Pv[:, i], y[va])[0])} for i in range(npc)],
                    "loadings": {}}
        for i in range(4):
            order = np.argsort(-np.abs(Vt[i]))[:8]
            R["pca"]["loadings"][f"PC{i+1}"] = [{"feature": num_cols[j], "loading": round(float(Vt[i, j]), 3)} for j in order]
        P_all = Z @ Vt[:npc].T
        pca_scores[tname] = pd.DataFrame(P_all, columns=[f"{tname}_PC{i+1}" for i in range(npc)], index=d.index)
        # 2D-score projection quality: how well do first k PCs reconstruct validation data
        R["pca"]["val_recon_cum"] = [float(1 - ((Z[va] - (Z[va] @ Vt[:k].T) @ Vt[:k]) ** 2).sum() / (Z[va] ** 2).sum()) for k in (2, 5, 10)]

        # --- 4. models
        Zc = pd.get_dummies(d[["U5_LOT", "U2_LOT", "U4_LOT", "Program Name"]].fillna("NA"), dtype=float)
        Zc = Zc.loc[:, Zc.to_numpy()[tr].sum(0) >= 5].to_numpy()
        models = {}
        lam, cvr2 = ridge_cv(Z[tr], y[tr], d.loc[tr, "VISUAL_ID"].to_numpy())
        w, m0 = ridge_fit(Z[tr], y[tr], lam)
        p_ridge = Z @ w + m0
        models["Ridge (numeric)"] = {"lambda": lam, "cv_r2_train": cvr2}
        Zall = np.hstack([Z, Zc])
        lam2, cvr22 = ridge_cv(Zall[tr], y[tr], d.loc[tr, "VISUAL_ID"].to_numpy())
        w2, m2 = ridge_fit(Zall[tr], y[tr], lam2)
        p_ridge_cat = Zall @ w2 + m2
        models["Ridge (numeric + lots/program)"] = {"lambda": lam2, "cv_r2_train": cvr22}
        # GBM with internal holdout for the number of rounds
        trn_idx = np.where(tr)[0]
        vids = d.loc[tr, "VISUAL_ID"].to_numpy()
        uvid = np.unique(vids)
        hold = set(RNG.choice(uvid, size=len(uvid) // 4, replace=False))
        hmask = np.array([v in hold for v in vids])
        g0 = GBM(n_rounds=400).fit(Z[trn_idx][~hmask], y[trn_idx][~hmask])
        staged = g0.staged_r2(Z[trn_idx][hmask], y[trn_idx][hmask])
        n_best = int(np.argmax(staged)) + 1
        gb = GBM(n_rounds=n_best).fit(Z[tr], y[tr])
        p_gbm = gb.predict(Z)
        models["Gradient boosting (depth 3)"] = {"rounds": n_best, "holdout_r2_train": float(max(staged))}
        perf = {}
        for nm, p in (("Ridge (numeric)", p_ridge), ("Ridge (numeric + lots/program)", p_ridge_cat), ("Gradient boosting (depth 3)", p_gbm)):
            perf[nm] = {"r2_train": r2(y[tr], p[tr]), "r2_val": r2(y[va], p[va]),
                        "spearman_val": float(stats.spearmanr(p[va], y[va])[0]), "auc_top10_val": auc(hot[va], p[va]),
                        "auc_top10_train": auc(hot[tr], p[tr])}
            perf[nm].update(models[nm])
        R["models"] = perf
        preds.loc[d.index, f"{tname}_pred_ridge"] = p_ridge
        preds.loc[d.index, f"{tname}_pred_ridge_cat"] = p_ridge_cat
        preds.loc[d.index, f"{tname}_pred_gbm"] = p_gbm

        # --- 5. feature-group ablation (ridge, train->val) and GBM permutation importance on validation
        abl = {}
        gnames = sorted(set(groups.values()))
        for g in gnames:
            cols = [i for i, c in enumerate(num_cols) if groups[c] == g]
            l, _ = ridge_cv(Z[tr][:, cols], y[tr], d.loc[tr, "VISUAL_ID"].to_numpy())
            wg, mg = ridge_fit(Z[tr][:, cols], y[tr], l)
            only = r2(y[va], Z[va][:, cols] @ wg + mg)
            rest = [i for i in range(len(num_cols)) if i not in cols]
            l2, _ = ridge_cv(Z[tr][:, rest], y[tr], d.loc[tr, "VISUAL_ID"].to_numpy())
            wr, mr = ridge_fit(Z[tr][:, rest], y[tr], l2)
            without = r2(y[va], Z[va][:, rest] @ wr + mr)
            abl[g] = {"r2_val_only": only, "r2_val_without": without, "n_features": len(cols)}
        # lots only
        wl_, ml_ = ridge_fit(Zc[tr], y[tr], 3.0)
        abl["Lots + program only (one-hot)"] = {"r2_val_only": r2(y[va], Zc[va] @ wl_ + ml_), "r2_val_without": None, "n_features": Zc.shape[1]}
        R["ablation"] = abl
        base_r2 = r2(y[va], p_gbm[va])
        imp = []
        Zv = Z[va].copy()
        yv = y[va]
        for j, c in enumerate(num_cols):
            drops = []
            for _ in range(5):
                Zp = Zv.copy()
                Zp[:, j] = RNG.permutation(Zp[:, j])
                drops.append(base_r2 - r2(yv, gb.predict(Zp)))
            imp.append((c, groups[c], float(np.mean(drops))))
        imp = pd.DataFrame(imp, columns=["feature", "group", "perm_importance_r2_drop"]).sort_values("perm_importance_r2_drop", ascending=False)
        imp.to_csv(HERE / f"analysis_importance_{tname}.csv", index=False)
        R["importance_top"] = imp.head(20).round(4).to_dict("records")
        gimp = {}
        for g in gnames:
            cols = [i for i, c in enumerate(num_cols) if groups[c] == g]
            drops = []
            for _ in range(5):
                Zp = Zv.copy()
                perm = RNG.permutation(len(Zp))
                Zp[:, cols] = Zp[perm][:, cols]
                drops.append(base_r2 - r2(yv, gb.predict(Zp)))
            gimp[g] = float(np.mean(drops))
        R["group_importance"] = gimp

        # --- 6. hot (top decile) vs rest on validation: rank-biserial
        rb = []
        for j, c in enumerate(num_cols):
            a, b = X[va][hot[va] == 1, j], X[va][hot[va] == 0, j]
            a, b = a[~np.isnan(a)], b[~np.isnan(b)]
            if len(a) > 5 and len(b) > 5:
                U_, p_ = stats.mannwhitneyu(a, b)
                rb.append((c, groups[c], float(2 * U_ / (len(a) * len(b)) - 1), float(p_), float(np.median(a)), float(np.median(b))))
        rb = pd.DataFrame(rb, columns=["feature", "group", "rank_biserial", "p", "median_hot", "median_rest"])
        rb["q"] = fdr_bh(rb["p"].to_numpy())
        rb = rb.reindex(rb["rank_biserial"].abs().sort_values(ascending=False).index)
        rb.to_csv(HERE / f"analysis_hot_vs_rest_{tname}.csv", index=False)
        R["hot_vs_rest_top"] = rb.head(15).round(4).to_dict("records")

        # --- 7. other dies' temperature and U5 geometry
        R["other_die_temp_corr"] = {c: {"rho_train": float(stats.spearmanr(d.loc[tr, c], y[tr], nan_policy="omit")[0]),
                                        "rho_val": float(stats.spearmanr(d.loc[va, c], y[va], nan_policy="omit")[0])} for c in DIE_TEMP}
        R["test_coverage_corr"] = {"N_instances_vs_score_rho": float(stats.spearmanr(d[f"{tname}_N_instances"], y)[0]),
                                   "Tmax_vs_N_instances_rho": float(stats.spearmanr(d[f"{tname}_N_instances"], d[f"{tname}_Tmax"])[0])}
        R["score_components_corr"] = float(stats.spearmanr(d[f"{tname}_Tmax"], d[f"{tname}_Dsame_max"])[0])

        # --- 8. spatial autocorrelation (Moran's I) of the score on U5 wafers, validation+train pooled
        mi = []
        for wid, g in d.dropna(subset=["U5_X", "U5_Y", "U5_WAFERID"]).groupby("U5_WAFERID"):
            if len(g) < 12:
                continue
            xy = g[["U5_X", "U5_Y"]].to_numpy(float)
            dist = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
            W = ((dist > 0) & (dist <= 2.0)).astype(float)
            if W.sum() < 10:
                continue
            z = g[tcol].to_numpy(float)
            z = z - z.mean()
            def moran(zz):
                return len(zz) / W.sum() * (zz @ W @ zz) / (zz @ zz)
            I = moran(z)
            null = np.array([moran(RNG.permutation(z)) for _ in range(299)])
            mi.append({"wafer": wid, "n": len(g), "I": float(I), "p": float((1 + (null >= I).sum()) / 300)})
        mi = pd.DataFrame(mi)
        if len(mi):
            R["moran"] = {"n_wafers": int(len(mi)), "mean_I": float(mi["I"].mean()), "frac_p_lt_0.05": float((mi["p"] < 0.05).mean()),
                          "fisher_p": float(stats.combine_pvalues(mi["p"], method="fisher")[1])}
            mi.to_csv(HERE / f"analysis_moran_{tname}.csv", index=False)
        res[tname] = R

    preds.to_parquet(HERE / "analysis_predictions.parquet", index=False)
    pd.concat(list(pca_scores.values()), axis=1).join(df[["Session"]]).to_parquet(HERE / "analysis_pca_scores.parquet")
    (HERE / "analysis_results.json").write_text(json.dumps(res, indent=2, default=float))
    print("done")


if __name__ == "__main__":
    main()
