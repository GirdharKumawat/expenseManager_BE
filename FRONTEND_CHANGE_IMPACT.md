# Frontend Change Impact & Refactoring Guide: Dynamic Monthly Carry-Forward Balances

This document describes the frontend impact of the backend's new dynamic monthly carry-forward balance endpoint and provides a concrete refactoring plan for `Frontend/expense-manager`.

---

## 1. Backend API Contract

### Endpoint
- **Method & Path:** `GET /api/transactions/monthly-summary` (also accepts trailing slash `GET /api/transactions/monthly-summary/`)
- **Authentication:** Required (`CookieJWTAuthentication` via `access_token` cookie, or `Authorization: Bearer <token>`).
- **Query Parameters (both optional):**
  - `year` (integer `1..9999`) — defaults to current local year.
  - `month` (integer `1..12`) — defaults to current local month.

### Success Response (`200 OK`)
> **Important:** Monetary values are serialized as fixed 2-decimal **strings** (matching `ExpenseSerializer.amount`) to avoid floating-point rounding issues. Parse with `Number(val)` for display formatting or integer paise math when doing client-side arithmetic.

```json
{
  "year": 2026,
  "month": 2,
  "opening_balance": "2000.00",
  "monthly_credit": "1200.00",
  "monthly_debit": "500.00",
  "monthly_net": "700.00",
  "closing_balance": "2700.00"
}
```

### Formula Reference
- `opening_balance = (total CREDIT - total DEBIT)` strictly before `year-month-01`
- `monthly_credit = total CREDIT` in `(year, month)`
- `monthly_debit = total DEBIT` in `(year, month)`
- `monthly_net = monthly_credit - monthly_debit`
- `closing_balance = opening_balance + monthly_net`
- No synthetic carry-forward transaction rows are returned in `GET /api/get/expenses/`.

### Error Responses
- `400 Bad Request`: Invalid `year` or `month` (e.g., `month=0`, `month=13`, `year=abc`):
  ```json
  {
    "error": {
      "month": ["Ensure this value is less than or equal to 12."]
    }
  }
  ```
- `401 Unauthorized`: Missing or expired JWT credentials (handled automatically by the refresh interceptor in `src/axios.js`).

---

## 2. Frontend Change Impact Matrix

| File | Current Behavior | Impact / Required Change |
| :--- | :--- | :--- |
| `src/features/expenses/expenseSlice.js` | Stores `{ loading, expenses }` only. | Add `monthlySummary` (plus `summaryLoading` / `summaryError` or loading flag) and reducers to store/clear it. |
| `src/features/expenses/useExpense.js` | Exposes `getExpenses`, `postExpense`, `postBulkExpenses`, `parseStatement`, `deleteExpense`. Mutations only update `state.expense.expenses`. | Add `getMonthlySummary({ year, month })`. Refresh the active month summary after `postExpense`, `postBulkExpenses`, and `deleteExpense` (especially important for backdated transactions). |
| `src/app/Home.jsx` | Computes `totalExpenses`, `totalIncome`, and `netBalance` client-side from `filteredExpenses` (`parseFloat`). Selecting a month shows only that month's delta without carry-forward. | Parse `monthFilter` (e.g. `"Dec 2026"`) into `{ year, month }`, call `getMonthlySummary`, and render **Opening Balance**, **Monthly Credits**, **Monthly Debits**, **Monthly Net**, and **Closing Balance** when viewing a month. |
| `src/app/ExpenseAnalysisPage.jsx` | Computes `totalExpenses`, `totalIncome`, and `netSavings` purely from `filteredExpenses` (`parseFloat`). | Optionally display `opening_balance` and `closing_balance` cards alongside `netSavings` when `monthFilter !== "all"`, using `getMonthlySummary`. |

---

## 3. Step-by-Step Frontend Refactor

### Step 1: Extend Redux State (`src/features/expenses/expenseSlice.js`)

Add `monthlySummary` and `summaryLoading` to `initialState` so multiple pages (`Home.jsx`, `ExpenseAnalysisPage.jsx`) can share the latest summary without duplicate requests:

```js
import { createSlice } from "@reduxjs/toolkit";

const initialState = {
    loading: "",
    summaryLoading: false,
    expenses: [],
    monthlySummary: null, // { year, month, opening_balance, monthly_credit, monthly_debit, monthly_net, closing_balance }
};

const expenseSlice = createSlice({
    name: "expenses",
    initialState,
    reducers: {
        setLoading(state, action) {
            state.loading = action.payload;
        },
        setSummaryLoading(state, action) {
            state.summaryLoading = action.payload;
        },
        setMonthlySummary(state, action) {
            state.monthlySummary = action.payload;
        },
        setExpenses(state, action) {
            state.expenses = action.payload;
        },
        addExpense(state, action) {
            state.expenses = [action.payload, ...state.expenses];
        },
        addExpensesBulk(state, action) {
            state.expenses = [...action.payload, ...state.expenses];
        },
        removeExpense(state, action) {
            state.expenses = state.expenses.filter((expense) => expense.id !== action.payload);
        },
    },
});

export const {
    setLoading,
    setSummaryLoading,
    setMonthlySummary,
    setExpenses,
    addExpense,
    addExpensesBulk,
    removeExpense,
} = expenseSlice.actions;

export default expenseSlice.reducer;
```

---

### Step 2: Add `getMonthlySummary` & Cache Invalidation (`src/features/expenses/useExpense.js`)

Add `getMonthlySummary` and ensure mutations re-fetch the currently viewed `(year, month)` summary so backdated additions, bulk statement imports, and deletions immediately update opening/closing balances.

```js
import {
    setExpenses,
    setLoading,
    setSummaryLoading,
    setMonthlySummary,
    removeExpense,
    addExpense,
    addExpensesBulk,
} from "./expenseSlice";

// Inside useExpense():
const monthlySummary = useSelector((state) => state.expense.monthlySummary);

const getMonthlySummary = async ({ year, month } = {}) => {
    try {
        dispatch(setSummaryLoading(true));
        const params = {};
        if (year != null) params.year = year;
        if (month != null) params.month = month;

        const response = await axiosAPI.get("api/transactions/monthly-summary", { params });
        if (response.status === 200) {
            dispatch(setMonthlySummary(response.data));
            return response.data;
        }
    } catch (error) {
        toast.error("Failed to fetch monthly balance summary", {
            duration: 3000,
            position: "top-center",
        });
        return null;
    } finally {
        dispatch(setSummaryLoading(false));
    }
};

const refreshActiveMonthlySummary = async () => {
    if (monthlySummary?.year && monthlySummary?.month) {
        await getMonthlySummary({ year: monthlySummary.year, month: monthlySummary.month });
    } else {
        await getMonthlySummary();
    }
};
```

Call `await refreshActiveMonthlySummary()` inside:
- `postExpense` (right after `dispatch(addExpense(data.data))`)
- `postBulkExpenses` (right after `dispatch(addExpensesBulk(data.data))`)
- `deleteExpense` (right after `dispatch(removeExpense(expenseId))`)

Return `getMonthlySummary` from `useExpense()`.

---

### Step 3: Parse `monthFilter` & Fetch Summary in `src/app/Home.jsx`

`Home.jsx` currently stores `monthFilter` as `"Dec 2026"` or `"all"`. Add a small helper to convert `"Dec 2026"` → `{ year: 2026, month: 12 }` (1-indexed for the backend):

```js
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const parseMonthFilter = (monthFilter) => {
    if (!monthFilter || monthFilter === "all") return null;
    const [monStr, yearStr] = monthFilter.split(" ");
    const monthIndex = MONTHS.indexOf(monStr);
    const year = Number(yearStr);
    if (monthIndex === -1 || !Number.isInteger(year)) return null;
    return { year, month: monthIndex + 1 };
};
```

Trigger `getMonthlySummary` whenever `monthFilter` changes:

```js
const { monthlySummary, summaryLoading } = useSelector((state) => state.expense);
const { getExpenses, getMonthlySummary, deleteExpense, postExpense } = useExpense();

useEffect(() => {
    const parsed = parseMonthFilter(monthFilter);
    if (parsed) {
        getMonthlySummary(parsed);
    }
}, [monthFilter]);
```

---

### Step 4: Update KPI Stat Cards in `src/app/Home.jsx`

Currently `Home.jsx` shows 3 cards (`Total Spent`, `Total Income`, `Net Cash Balance`) computed from `filteredExpenses`.

With dynamic carry-forward balances:
1. **When a specific month is selected (`monthFilter !== "all"`) and no sub-filters (`selectedCategories`, `paymentType`, `transactionTypeFilter`, `searchQuery`) are narrowing the list:**
   - **Opening Balance:** `Number(monthlySummary?.opening_balance ?? 0)` (carried forward from all months prior to the selected month; can be negative).
   - **Monthly Credits:** `Number(monthlySummary?.monthly_credit ?? 0)`
   - **Monthly Debits:** `Number(monthlySummary?.monthly_debit ?? 0)`
   - **Monthly Net:** `Number(monthlySummary?.monthly_net ?? 0)` (`monthly_credit - monthly_debit`)
   - **Closing Balance:** `Number(monthlySummary?.closing_balance ?? 0)` (`opening_balance + monthly_net`)

2. **When `monthFilter === "all"` or additional client-side filters are active:**
   - Keep the existing client-side `filteredExpenses` totals for the filtered subset (switching from `parseFloat` to integer paise math `Math.round(Number(x) * 100)` / 100 to prevent JS float drift), and optionally label the card `"Filtered Net"` vs `"Closing Balance"` so users clearly distinguish filtered totals from true account carry-forward balances.

Example formatting helper:

```js
const formatINR = (value) =>
    Number(value || 0).toLocaleString("en-IN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    });
```

Example UI adjustment for the Balance card:
- Show `Closing Balance: ₹{formatINR(monthlySummary?.closing_balance)}` as the primary figure.
- Show subtitle / breakdown badge: `Opening: ₹{formatINR(monthlySummary?.opening_balance)} • Net: ₹{formatINR(monthlySummary?.monthly_net)}`.
- Color negative `opening_balance` or `closing_balance` with `text-rose-600` (already used for `netBalance < 0`).

---

### Step 5: Update `src/app/ExpenseAnalysisPage.jsx`

In `ExpenseAnalysisPage.jsx`:
- Reuse `parseMonthFilter(monthFilter)` and `getMonthlySummary(parsed)` when `monthFilter !== "all"`.
- In the KPI summary strip (`totalExpenses`, `totalIncome`, `netSavings`), display:
  - `Opening Balance` (`monthlySummary.opening_balance`)
  - `Closing Balance` (`monthlySummary.closing_balance`)
  - Keep `netSavings` labeled as `"Monthly Net"` when `monthFilter !== "all"` so it matches `monthlySummary.monthly_net`.
- Avoid `new Date(expense.date)` timezone shifts when grouping `"YYYY-MM-DD"` dates: split `"YYYY-MM-DD"` directly (`const [y, m, d] = expense.date.split("-").map(Number)`) instead of `new Date(expense.date)` so UTC midnight doesn't shift dates backward in negative-offset timezones.

---

## 4. QA & Edge-Case Checklist for Frontend

- [ ] **Positive carry-forward:** Add `5000` CREDIT and `3000` DEBIT in Month 1 → switch `monthFilter` to Month 2 → verify `opening_balance` is `2000.00` and `closing_balance` reflects Month 2 net.
- [ ] **Negative carry-forward:** Month 1 net `< 0` → Month 2 `opening_balance` displays negative value cleanly (`-₹1,500.00` in red).
- [ ] **Year rollover:** Transactions in `Dec 2025` carry forward into `Jan 2026` (`?year=2026&month=1`).
- [ ] **Backdated add/import/delete:** Adding or deleting a transaction in an earlier month immediately refreshes `monthlySummary` for the currently viewed month without a full page reload.
- [ ] **Month dropdown order & empty months:** Ensure the month selector still allows picking adjacent/current months even if a month has zero transactions (since a month with zero transactions still has a non-zero `opening_balance` and `closing_balance` carried forward!).
- [ ] **No duplicate synthetic rows:** Transaction list in `Home.jsx` continues showing only real transactions returned by `api/get/expenses/`.
