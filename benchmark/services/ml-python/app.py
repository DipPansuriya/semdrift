import torch
from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict


torch.set_num_threads(1)
torch.use_deterministic_algorithms(True)
WEIGHTS = torch.tensor([0.04, 1.0], dtype=torch.float64, device="cpu")
app = FastAPI(title="SemDrift deterministic prediction stub", version="0.1.0")


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Order(WireModel):
    subtotal: float
    tax: float
    total: float
    currency: str
    created_at: str
    updated_at: str
    latency_ms: float
    risk_score: float
    status: str
    coupon_code: str | None


class Prediction(WireModel):
    risk_score: float
    prediction: float
    lower_bound: float
    upper_bound: float


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/predict", response_model=Prediction, operation_id="predict")
def predict(order: Order) -> Prediction:
    with torch.inference_mode():
        features = torch.tensor([order.total, order.risk_score], dtype=torch.float64, device="cpu")
        amount, risk = (features * WEIGHTS).tolist()
    return Prediction(
        risk_score=risk,
        prediction=round(amount, 6),
        lower_bound=round(amount * 0.8, 6),
        upper_bound=round(amount * 1.2, 6),
    )
