"""Causal formula interpreter. No user-supplied code is executed by Python."""

import ast
from collections.abc import Mapping

import numpy as np
import polars as pl

from trad.indicators.builtin import (
    atr_array,
    ema_array,
    rsi_array,
    shift_causal_array,
    sma_array,
)


def calculate(df: pl.DataFrame, code: str, params: Mapping[str, float]) -> np.ndarray:
    tree = ast.parse(code.strip())
    if len(tree.body) != 1 or len(list(ast.walk(tree))) > 90:
        raise ValueError("請輸入單一公式或只有一個 return 的 indicator 函式")
    root = tree.body[0]
    if isinstance(root, ast.Expr):
        expression = root.value
    elif (
        isinstance(root, ast.FunctionDef)
        and root.name == "indicator"
        and not root.decorator_list
        and len(root.body) == 1
        and isinstance(root.body[0], ast.Return)
        and root.body[0].value is not None
    ):
        expression = root.body[0].value
    else:
        raise ValueError("Python 模式只接受 def indicator(...) 及單一 return 公式")
    env = {
        name: df[name].to_numpy().astype(np.float64) for name in ("open", "high", "low", "close", "volume")
    }

    def evaluate(node: ast.expr) -> np.ndarray:
        if isinstance(node, ast.Name) and node.id in env:
            return env[node.id]
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return np.full(len(df), float(node.value))
        if isinstance(node, ast.Name) and node.id in params:
            return np.full(len(df), params[node.id])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -evaluate(node.operand)
        if isinstance(node, ast.BinOp):
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return np.divide(left, right)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            fn = node.func.id
            if len(node.args) != (1 if fn == "atr" else 2):
                raise ValueError("函式參數數量有誤")
            arg = node.args[-1]
            p = (
                params.get(arg.id)
                if isinstance(arg, ast.Name)
                else arg.value
                if isinstance(arg, ast.Constant)
                else None
            )
            if not isinstance(p, (int, float)) or not 1 <= p <= 200 or int(p) != p:
                raise ValueError("週期必須是 1 到 200 的整數，不能引用未來資料")
            period = int(p)
            if fn == "atr":
                return atr_array(env["high"], env["low"], env["close"], period)
            if fn in ("sma", "ema", "rsi", "shift"):
                return {"sma": sma_array, "ema": ema_array, "rsi": rsi_array, "shift": shift_causal_array}[
                    fn
                ](evaluate(node.args[0]), period)
        raise ValueError("僅支援 OHLCV、參數、四則運算、sma、ema、rsi、atr 和 shift")

    with np.errstate(all="ignore"):
        values = evaluate(expression)
    if np.isinf(values).any():
        raise ValueError("公式出現無限值，請檢查分母")
    return values


def certify(df: pl.DataFrame, code: str, params: Mapping[str, float]) -> list[int]:
    full = calculate(df, code, params)
    if not np.isfinite(full).any():
        raise ValueError("公式沒有產生有效數值")
    cuts = [120, 180, 230]
    for cut in cuts:
        if not np.allclose(full[:cut], calculate(df.head(cut), code, params), equal_nan=True):
            raise ValueError("截斷檢查未通過")
    return cuts
