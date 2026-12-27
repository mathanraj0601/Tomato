# Multiplication

## Result

Recorded during a [routing demo](main.py) run against the deployed gateway.

```text
gpt-6-luna (tool=multiply)
multiply({'a': 25, 'b': 48}) returned 1200
25 × 48 = 1200.
```

## Implementation

The [routing demo](main.py#L45) asks Luna to call `multiply`. The client checks the tool name, runs the Python function locally and sends the result back to Luna for the final answer. This takes two gateway requests.

```python
@tool
def multiply(a: int, b: int) -> int:
    """Multiply two integers."""
    return a * b
```
