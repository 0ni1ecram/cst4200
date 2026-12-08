# -*- coding: utf-8 -*-
import dataiku
import pandas as pd, numpy as np
from dataiku import pandasutils as pdu
"""
Association Rule Mining (Apriori) — pure Python implementation.

Input : pandas DataFrame, long format (Member_number, Date, itemDescription)
Output: pandas DataFrames (itemsets_df, rules_df)

The mining algorithm uses only the Python standard library; pandas is used
only for the input/output DataFrames. scikit-learn is optional (one-hot view).

Metrics produced per rule  A -> B:
    support     = P(A ∪ B)
    confidence  = P(B | A)            = supp(A∪B) / supp(A)
    lift        = conf / supp(B)
    leverage    = supp(A∪B) - supp(A)*supp(B)
    conviction  = (1 - supp(B)) / (1 - conf)
"""

from itertools import combinations
from collections import defaultdict
import math


# ----------------------------------------------------------------------
# 1. DataFrame -> transactions
# ----------------------------------------------------------------------
def transactions_from_dataframe(df,
                                member_col="Member_number",
                                date_col="Date",
                                item_col="itemDescription",
                                group_by="visit",
                                min_items=2,
                                item_sep=None):
    """
    Build transactions from a LONG-format pandas DataFrame (one row per item):

        Member_number | Date       | itemDescription
        1808          | 21/07/2015 | tropical fruit
        1808          | 21/07/2015 | whole milk
        2552          | 05/01/2015 | whole milk

    Rows are grouped into baskets:
        group_by="visit"  -> one basket per (member, date)    [basket analysis]
        group_by="member" -> one basket per member, all dates [customer-level]
    Duplicate items within a basket count once.
    item_sep: set to "," only if some cells hold several comma-joined items.
    """
    missing = [c for c in (member_col, date_col, item_col) if c not in df.columns]
    if missing:
        raise ValueError(f"Columns not found: {missing}. DataFrame has: {list(df.columns)}")

    baskets = defaultdict(set)
    for member, date, item in df[[member_col, date_col, item_col]].itertuples(index=False, name=None):
        if item is None or (isinstance(item, float) and math.isnan(item)):
            continue
        item = str(item).strip().lower()
        if not item:
            continue
        key = str(member).strip() if group_by == "member" else (str(member).strip(), str(date).strip())
        if item_sep:
            baskets[key].update(x.strip() for x in item.split(item_sep) if x.strip())
        else:
            baskets[key].add(item)

    return [frozenset(v) for v in baskets.values() if len(v) >= min_items]


# ----------------------------------------------------------------------
# 2. Apriori: frequent itemsets
# ----------------------------------------------------------------------
def _count_support(transactions, candidates):
    counts = defaultdict(int)
    for t in transactions:
        for c in candidates:
            if c <= t:          # subset test on frozensets
                counts[c] += 1
    return counts


def _generate_candidates(prev_frequent, k):
    """Join step + prune step (all (k-1)-subsets must be frequent)."""
    prev = sorted(prev_frequent, key=lambda s: sorted(s))
    prev_set = set(prev_frequent)
    candidates = set()
    for i in range(len(prev)):
        for j in range(i + 1, len(prev)):
            union = prev[i] | prev[j]
            if len(union) != k:
                continue
            if all(frozenset(sub) in prev_set for sub in combinations(union, k - 1)):
                candidates.add(union)
    return candidates


def apriori(transactions, min_support=0.05, max_len=None, verbose=False):
    """
    Returns dict {frozenset(itemset): support_fraction}.
    min_support: fraction in (0, 1] or absolute count if >= 1 and int.
    """
    n = len(transactions)
    if n == 0:
        return {}
    min_count = min_support if (isinstance(min_support, int) and min_support >= 1) \
        else math.ceil(min_support * n)

    # L1
    item_counts = defaultdict(int)
    for t in transactions:
        for item in t:
            item_counts[frozenset([item])] += 1
    current = {s: c for s, c in item_counts.items() if c >= min_count}

    frequent = {}
    k = 1
    while current:
        if verbose:
            print(f"  L{k}: {len(current)} frequent itemsets")
        frequent.update({s: c / n for s, c in current.items()})
        k += 1
        if max_len and k > max_len:
            break
        candidates = _generate_candidates(current.keys(), k)
        if not candidates:
            break
        # Shrink transactions: drop ones too short to contain a k-itemset
        transactions = [t for t in transactions if len(t) >= k]
        counts = _count_support(transactions, candidates)
        current = {s: c for s, c in counts.items() if c >= min_count}
    return frequent


# ----------------------------------------------------------------------
# 3. Rule generation
# ----------------------------------------------------------------------
def generate_rules(frequent_itemsets, min_confidence=0.5, min_lift=None):
    rules = []
    for itemset, supp_ab in frequent_itemsets.items():
        if len(itemset) < 2:
            continue
        for r in range(1, len(itemset)):
            for antecedent in combinations(itemset, r):
                A = frozenset(antecedent)
                B = itemset - A
                supp_a = frequent_itemsets[A]       # guaranteed by Apriori property
                supp_b = frequent_itemsets[B]
                conf = supp_ab / supp_a
                if conf < min_confidence:
                    continue
                lift = conf / supp_b
                if min_lift is not None and lift < min_lift:
                    continue
                leverage = supp_ab - supp_a * supp_b
                conviction = math.inf if conf == 1 else (1 - supp_b) / (1 - conf)
                rules.append({
                    "antecedent": A,
                    "consequent": B,
                    "antecedent_support": supp_a,
                    "consequent_support": supp_b,
                    "support": supp_ab,
                    "confidence": conf,
                    "lift": lift,
                    "leverage": leverage,
                    "conviction": conviction,
                })
    return rules


def sort_rules(rules, by="lift", descending=True):
    return sorted(rules, key=lambda r: (r[by], r["confidence"], r["support"]),
                  reverse=descending)


# ----------------------------------------------------------------------
# 4. Output helpers
# ----------------------------------------------------------------------
def _fmt(s):
    return "{" + ", ".join(sorted(s)) + "}"


def print_itemsets(frequent, top=20):
    print(f"\n{'Itemset':<45}{'Support':>10}")
    print("-" * 55)
    for s, sup in sorted(frequent.items(), key=lambda x: (-x[1], len(x[0])))[:top]:
        print(f"{_fmt(s):<45}{sup:>10.3f}")


def print_rules(rules, top=20):
    hdr = f"{'Antecedent':<30}{'Consequent':<22}{'Supp':>7}{'Conf':>7}{'Lift':>7}{'Lev':>8}{'Conv':>8}"
    print("\n" + hdr)
    print("-" * len(hdr))
    for r in rules[:top]:
        conv = "inf" if math.isinf(r["conviction"]) else f"{r['conviction']:.2f}"
        print(f"{_fmt(r['antecedent']):<30}{_fmt(r['consequent']):<22}"
              f"{r['support']:>7.3f}{r['confidence']:>7.3f}{r['lift']:>7.2f}"
              f"{r['leverage']:>8.3f}{conv:>8}")


def rules_to_dataframe(rules):
    """Rules -> pandas DataFrame (antecedent/consequent as readable strings)."""
    import pandas as pd
    cols = ["antecedent", "consequent", "antecedent_len", "consequent_len",
            "antecedent_support", "consequent_support", "support",
            "confidence", "lift", "leverage", "conviction"]
    rows = []
    for r in rules:
        row = dict(r)
        row["antecedent_len"] = len(r["antecedent"])
        row["consequent_len"] = len(r["consequent"])
        row["antecedent"] = ", ".join(sorted(r["antecedent"]))
        row["consequent"] = ", ".join(sorted(r["consequent"]))
        rows.append(row)
    return pd.DataFrame(rows, columns=cols)


def itemsets_to_dataframe(frequent):
    import pandas as pd
    rows = [{"itemset": ", ".join(sorted(s)), "length": len(s), "support": sup}
            for s, sup in frequent.items()]
    return (pd.DataFrame(rows, columns=["itemset", "length", "support"])
              .sort_values(["support", "length"], ascending=[False, True])
              .reset_index(drop=True))


def mine_association_rules(df,
                           min_support=0.005,
                           min_confidence=0.05,
                           min_lift=1.0,
                           max_len=3,
                           group_by="visit",
                           sort_by="lift",
                           verbose=True,
                           **column_kwargs):
    """
    One-call pipeline: DataFrame in -> (itemsets_df, rules_df) out.
    column_kwargs are passed to transactions_from_dataframe
    (member_col, date_col, item_col, min_items, item_sep).
    """
    transactions = transactions_from_dataframe(df, group_by=group_by, **column_kwargs)
    if verbose:
        n_items = len({i for t in transactions for i in t})
        avg = sum(map(len, transactions)) / max(len(transactions), 1)
        print(f"Transactions: {len(transactions)} | distinct items: {n_items} | "
              f"avg basket size: {avg:.2f}")
    freq = apriori(transactions, min_support=min_support, max_len=max_len, verbose=verbose)
    rules = sort_rules(generate_rules(freq, min_confidence, min_lift), by=sort_by)
    if verbose:
        print(f"{len(freq)} frequent itemsets, {len(rules)} rules")
    return itemsets_to_dataframe(freq), rules_to_dataframe(rules)


# ----------------------------------------------------------------------
# 5. Optional: one-hot view via scikit-learn (not required by the algorithm)
# ----------------------------------------------------------------------
def to_one_hot(transactions):
    try:
        from sklearn.preprocessing import MultiLabelBinarizer
    except ImportError:
        print("scikit-learn not installed; skipping one-hot view.")
        return None, None
    mlb = MultiLabelBinarizer()
    X = mlb.fit_transform([sorted(t) for t in transactions])
    return X, list(mlb.classes_)

 

# Read recipe inputs
grocery = dataiku.Dataset("grocery")
grocery_df = grocery.get_dataframe()


# ---- Mine -----------------------------------------------------------
itemsets_df, rules_df = mine_association_rules(
    grocery_df,
    min_support=0.005,        # use ~0.002-0.005 on the full grocery dataset
    min_confidence=0.1,     # use ~0.05-0.1 on the full grocery dataset
    min_lift=0.8,
    max_len=3,
    group_by="visit",       # or "member"
    member_col="Member_number",
    date_col="Date",
    item_col="itemDescription",
)

#pd.set_option("display.width", 200)
#pd.set_option("display.max_columns", 20)
#print("\nTop itemsets:\n", itemsets_df.head(15).to_string(index=False))
#print("\nTop rules:\n", rules_df.head(20).round(3).to_string(index=False))


# Write recipe outputs
grocery_basket = dataiku.Dataset("grocery_basket")
grocery_basket.write_with_schema(rules_df)

grocery_items = dataiku.Dataset("grocery_items")
grocery_items.write_with_schema(itemsets_df)


  