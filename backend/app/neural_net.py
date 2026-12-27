"""A small neural network, written out by hand with NumPy (no ML library).

The sales forecast (app/forecast.py) uses it. It is kept on its own so that
each step of how a neural network works can be read, and tested, by itself.

The neuron
----------
A neuron takes inputs x1 .. xn, multiplies each by its own weight, adds
them up with a bias, and passes the sum through an activation function:

    z = w1*x1 + w2*x2 + ... + wn*xn + b      the weighted sum
    a = ReLU(z) = max(0, z)                   the activation

The weights and the bias are what the neuron learns. ReLU makes the
neuron "fire" only when its weighted sum is above zero; that is what lets
a network of neurons learn shapes that are not straight lines.

The network
-----------
Neurons are arranged in layers, and each layer's outputs are the next
layer's inputs:

    inputs (35)  ->  hidden layer (16 neurons, ReLU)  ->  output layer (7 neurons)

The output neurons have no activation: they give the forecast itself,
which can be any size. A whole layer is one matrix product, Z = X @ W + b:
row i of X is one example, and column j of W holds neuron j's weights.

Learning (training)
-------------------
1. Forward pass: work out the outputs for a batch of examples.
2. Loss: how wrong they are, as the mean squared error
       L = mean((output - target)^2)
3. Backward pass (backpropagation): the chain rule gives the gradient of
   the loss for every weight (how much the loss changes when that weight
   changes), layer by layer from the output back to the input.
4. Update: move every weight a small step against its gradient. Adam does
   this, adapting the step for each weight from its recent gradients.

That is repeated over many passes through the data (epochs). The examples
are shuffled each epoch and fed in small batches. Some examples are held
back for validation and never trained on: when their error stops falling,
training stops and the weights that did best on them are kept (early
stopping), so the network learns the pattern rather than the noise.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np


def relu(z: np.ndarray) -> np.ndarray:
    """The activation: max(0, z) for each value."""
    return np.maximum(z, 0.0)


@dataclass(frozen=True)
class TrainingResult:
    """What a training run did."""
    epochs_run: int                  # passes over the training data
    best_epoch: int                  # the epoch whose weights were kept (1 = the first)
    train_loss: float                # mean squared error on the training data, best epoch
    validation_loss: float | None    # on the validation data, best epoch (None without any)
    history: list[tuple[float, float | None]] = field(default_factory=list, repr=False)


class NeuralNetwork:
    """A feed-forward network with one hidden layer of ReLU neurons."""

    def __init__(self, n_inputs: int, n_hidden: int, n_outputs: int, *, seed: int = 0):
        if min(n_inputs, n_hidden, n_outputs) < 1:
            raise ValueError("Every layer needs at least one neuron.")
        rng = np.random.default_rng(seed)
        # Start from small random weights, scaled to the number of inputs
        # (He initialisation for ReLU), so signals neither die out nor blow
        # up as they pass through. Biases start at zero.
        self.W1 = rng.normal(0.0, math.sqrt(2.0 / n_inputs), size=(n_inputs, n_hidden))
        self.b1 = np.zeros(n_hidden)
        self.W2 = rng.normal(0.0, math.sqrt(1.0 / n_hidden), size=(n_hidden, n_outputs))
        self.b2 = np.zeros(n_outputs)

    # ---- Shape ------------------------------------------------------------

    @property
    def shape(self) -> tuple[int, int, int]:
        """(inputs, hidden neurons, outputs)."""
        return self.W1.shape[0], self.W1.shape[1], self.W2.shape[1]

    @property
    def parameter_count(self) -> int:
        """How many numbers the network learns: every weight and bias."""
        return sum(p.size for p in self._parameters())

    def _parameters(self) -> list[np.ndarray]:
        return [self.W1, self.b1, self.W2, self.b2]

    # ---- Forward pass ---------------------------------------------------

    def forward(self, X: np.ndarray) -> tuple[np.ndarray, tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """The outputs for each row of X, and what the backward pass needs."""
        Z1 = X @ self.W1 + self.b1      # each hidden neuron's weighted sum
        H = relu(Z1)                    # ... through its activation
        Y = H @ self.W2 + self.b2       # each output neuron's weighted sum
        return Y, (X, Z1, H)

    def predict(self, X: np.ndarray) -> np.ndarray:
        return self.forward(_matrix(X, self.shape[0], "X"))[0]

    @staticmethod
    def loss(output: np.ndarray, target: np.ndarray) -> float:
        """The mean squared error."""
        return float(np.mean((output - target) ** 2))

    # ---- Backward pass (backpropagation) -------------------------------

    def gradients(self, X: np.ndarray, target: np.ndarray) -> tuple[float, list[np.ndarray]]:
        """The loss on (X, target), and its gradient for W1, b1, W2 and b2:
        the chain rule, applied from the output back to the input."""
        Y, (X, Z1, H) = self.forward(X)
        dY = 2.0 * (Y - target) / Y.size    # how the loss changes with each output
        dW2 = H.T @ dY                      # ... with each output weight
        db2 = dY.sum(axis=0)
        dH = dY @ self.W2.T                 # the error passed back to the hidden neurons
        dZ1 = dH * (Z1 > 0)                 # ReLU passes it back only where the neuron fired
        dW1 = X.T @ dZ1
        db1 = dZ1.sum(axis=0)
        return self.loss(Y, target), [dW1, db1, dW2, db2]

    # ---- Training -------------------------------------------------------

    def train(
        self,
        X: np.ndarray,
        Y: np.ndarray,
        X_val: np.ndarray | None = None,
        Y_val: np.ndarray | None = None,
        *,
        epochs: int = 400,
        batch_size: int = 32,
        learning_rate: float = 0.003,
        weight_decay: float = 1e-4,
        patience: int = 30,
        seed: int = 0,
    ) -> TrainingResult:
        """Mini-batch training with Adam. With validation data, it stops
        once the validation loss hasn't improved for [patience] epochs and
        keeps the best weights; without, it runs all [epochs]. weight_decay
        gently pulls the weights (not the biases) towards zero, so no single
        input is leaned on too hard."""
        n_in, _, n_out = self.shape
        X, Y = _matrix(X, n_in, "X"), _matrix(Y, n_out, "Y")
        if len(X) != len(Y) or len(X) == 0:
            raise ValueError("X and Y need the same number of rows, at least one.")
        validating = X_val is not None and Y_val is not None and len(X_val) > 0
        if validating:
            X_val, Y_val = _matrix(X_val, n_in, "X_val"), _matrix(Y_val, n_out, "Y_val")
            if len(X_val) != len(Y_val):
                raise ValueError("X_val and Y_val need the same number of rows.")

        rng = np.random.default_rng(seed)
        params = self._parameters()
        decays = [True, False, True, False]                 # weights decay, biases don't
        m = [np.zeros_like(p) for p in params]              # Adam: average gradient
        v = [np.zeros_like(p) for p in params]              # Adam: average squared gradient
        beta1, beta2, eps = 0.9, 0.999, 1e-8
        step = 0

        best = math.inf
        best_params = [p.copy() for p in params]
        best_epoch, best_train, best_val = 0, math.nan, None
        history: list[tuple[float, float | None]] = []
        waited = 0
        epoch = 0
        for epoch in range(1, epochs + 1):
            order = rng.permutation(len(X))
            for start in range(0, len(X), batch_size):
                batch = order[start:start + batch_size]
                _, grads = self.gradients(X[batch], Y[batch])
                step += 1
                for i, (p, g) in enumerate(zip(params, grads)):
                    if decays[i]:
                        g = g + weight_decay * p
                    m[i] = beta1 * m[i] + (1 - beta1) * g
                    v[i] = beta2 * v[i] + (1 - beta2) * g * g
                    m_hat = m[i] / (1 - beta1 ** step)
                    v_hat = v[i] / (1 - beta2 ** step)
                    p -= learning_rate * m_hat / (np.sqrt(v_hat) + eps)   # in place: params are self's arrays

            train_loss = self.loss(self.predict(X), Y)
            val_loss = self.loss(self.predict(X_val), Y_val) if validating else None
            history.append((train_loss, val_loss))
            score = val_loss if validating else train_loss
            if score < best - 1e-12:
                best, best_epoch, best_train, best_val = score, epoch, train_loss, val_loss
                best_params = [p.copy() for p in params]
                waited = 0
            else:
                waited += 1
                if validating and waited >= patience:
                    break

        for p, kept in zip(params, best_params):
            p[...] = kept
        return TrainingResult(epochs_run=epoch, best_epoch=best_epoch, train_loss=best_train,
                              validation_loss=best_val, history=history)

    # ---- Saving and loading ---------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Every weight and bias as plain numbers (JSON-ready), so a trained
        network can be stored in the database and read back exactly."""
        return {"shape": list(self.shape), "W1": self.W1.tolist(), "b1": self.b1.tolist(),
                "W2": self.W2.tolist(), "b2": self.b2.tolist()}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NeuralNetwork:
        n_in, n_hidden, n_out = (int(n) for n in data["shape"])
        network = cls(n_in, n_hidden, n_out)
        for name, want in (("W1", (n_in, n_hidden)), ("b1", (n_hidden,)), ("W2", (n_hidden, n_out)), ("b2", (n_out,))):
            values = np.asarray(data[name], dtype=float)
            if values.shape != want or not np.all(np.isfinite(values)):
                raise ValueError(f"Saved network: {name} should be {want} finite numbers.")
            setattr(network, name, values)
        return network


def _matrix(values: Any, columns: int, name: str) -> np.ndarray:
    array = np.asarray(values, dtype=float)
    if array.ndim != 2 or array.shape[1] != columns:
        raise ValueError(f"{name} must have {columns} columns.")
    if not np.all(np.isfinite(array)):
        raise ValueError(f"{name} holds a value that isn't a finite number.")
    return array
