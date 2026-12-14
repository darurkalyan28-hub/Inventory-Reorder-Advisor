from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Inventory Reorder Advisor", page_icon="📦", layout="wide")

REQUIRED_COLUMNS = [
    "sku",
    "product_name",
    "supplier",
    "stock_on_hand",
    "avg_daily_sales",
    "lead_time_days",
    "unit_cost",
]
DEFAULT_FILE = Path(__file__).parent / "inventory.csv"


@st.cache_data
def load_data(source) -> pd.DataFrame:
    df = pd.read_csv(source)
    df.columns = df.columns.str.strip().str.lower()
    return df


def validate(df: pd.DataFrame) -> list:
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        return missing
    for col in ["stock_on_hand", "avg_daily_sales", "lead_time_days", "unit_cost"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return []


def analyse(df: pd.DataFrame, safety_days: int, cover_days: int) -> pd.DataFrame:
    out = df.copy()
    sales = out["avg_daily_sales"].replace(0, np.nan)

    out["days_of_stock"] = (out["stock_on_hand"] / sales).round(1)
    out["safety_stock"] = np.ceil(out["avg_daily_sales"] * safety_days)
    out["reorder_point"] = np.ceil(out["avg_daily_sales"] * out["lead_time_days"] + out["safety_stock"])

    target_stock = out["avg_daily_sales"] * (out["lead_time_days"] + cover_days) + out["safety_stock"]
    out["suggested_order_qty"] = np.ceil(np.maximum(target_stock - out["stock_on_hand"], 0)).astype(int)
    out.loc[out["stock_on_hand"] > out["reorder_point"], "suggested_order_qty"] = 0
    out["order_cost_inr"] = (out["suggested_order_qty"] * out["unit_cost"]).round(2)

    def status(row):
        if row["avg_daily_sales"] == 0:
            return "⚪ No sales"
        if row["days_of_stock"] < row["lead_time_days"]:
            return "🔴 Critical"
        if row["stock_on_hand"] <= row["reorder_point"]:
            return "🟠 Reorder"
        return "🟢 OK"

    out["status"] = out.apply(status, axis=1)
    return out


st.title("📦 Inventory Reorder Advisor")
st.caption("Find out what to reorder, how much, and from whom.")

# ---------- Sidebar ----------
with st.sidebar:
    st.header("Settings")
    uploaded = st.file_uploader("Upload inventory CSV", type="csv")
    safety_days = st.slider("Safety stock (days of sales)", 0, 30, 3)
    cover_days = st.slider("Order enough to cover (days after delivery)", 7, 90, 30)
    st.markdown("---")
    st.markdown(
        "**Required columns**  \n"
        + ", ".join(f"`{c}`" for c in REQUIRED_COLUMNS)
    )

# ---------- Load data ----------
if uploaded is not None:
    raw = load_data(uploaded)
elif DEFAULT_FILE.exists():
    raw = load_data(DEFAULT_FILE)
    st.info("Showing the sample `inventory.csv`. Upload your own file from the sidebar.")
else:
    st.warning("Upload an inventory CSV from the sidebar to get started.")
    st.stop()

missing = validate(raw)
if missing:
    st.error(f"Your file is missing these columns: {', '.join(missing)}")
    st.stop()

raw = raw.dropna(subset=["stock_on_hand", "avg_daily_sales", "lead_time_days", "unit_cost"])
result = analyse(raw, safety_days, cover_days)

# ---------- Filters ----------
col_a, col_b = st.columns(2)
suppliers = sorted(result["supplier"].dropna().unique())
chosen_suppliers = col_a.multiselect("Supplier", suppliers, default=suppliers)
statuses = ["🔴 Critical", "🟠 Reorder", "🟢 OK", "⚪ No sales"]
chosen_status = col_b.multiselect("Status", statuses, default=statuses)

view = result[result["supplier"].isin(chosen_suppliers) & result["status"].isin(chosen_status)]

# ---------- KPIs ----------
k1, k2, k3, k4 = st.columns(4)
k1.metric("Products", len(view))
k2.metric("Critical", int((view["status"] == "🔴 Critical").sum()))
k3.metric("Need reorder", int((view["status"] == "🟠 Reorder").sum()))
k4.metric("Total order cost", f"₹{view['order_cost_inr'].sum():,.0f}")

# ---------- Table ----------
st.subheader("Reorder recommendations")
order = {"🔴 Critical": 0, "🟠 Reorder": 1, "🟢 OK": 2, "⚪ No sales": 3}
table = view.sort_values(by="status", key=lambda s: s.map(order))
st.dataframe(
    table[
        [
            "status", "sku", "product_name", "supplier", "stock_on_hand",
            "avg_daily_sales", "days_of_stock", "lead_time_days",
            "reorder_point", "suggested_order_qty", "unit_cost", "order_cost_inr",
        ]
    ],
    use_container_width=True,
    hide_index=True,
    column_config={
        "unit_cost": st.column_config.NumberColumn("Unit cost (₹)", format="₹%.2f"),
        "order_cost_inr": st.column_config.NumberColumn("Order cost (₹)", format="₹%.2f"),
    },
)

# ---------- Supplier summary ----------
to_order = view[view["suggested_order_qty"] > 0]
if not to_order.empty:
    st.subheader("Purchase summary by supplier")
    summary = (
        to_order.groupby("supplier")
        .agg(items=("sku", "count"), units=("suggested_order_qty", "sum"), cost_inr=("order_cost_inr", "sum"))
        .reset_index()
        .sort_values("cost_inr", ascending=False)
    )
    st.dataframe(summary, use_container_width=True, hide_index=True)

    st.download_button(
        "⬇️ Download purchase list (CSV)",
        to_order.to_csv(index=False).encode("utf-8"),
        file_name="purchase_list.csv",
        mime="text/csv",
    )

# ---------- Chart ----------
st.subheader("Days of stock left vs supplier lead time")
chart = view.set_index("sku")[["days_of_stock", "lead_time_days"]].fillna(0)
st.bar_chart(chart)

with st.expander("How the numbers are calculated"):
    st.markdown(
        """
- **Days of stock** = stock on hand ÷ average daily sales
- **Safety stock** = average daily sales × safety days
- **Reorder point** = average daily sales × lead time + safety stock
- **Critical**: stock will run out before a new order could arrive
- **Reorder**: stock is at or below the reorder point
- **Suggested order qty** = enough to cover lead time + cover days + safety stock, minus current stock
"""
    )
