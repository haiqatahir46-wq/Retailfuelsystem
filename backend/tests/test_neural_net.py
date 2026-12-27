"""The hand-written neural network (app/neural_net.py): its maths and its learning."""
import json

import numpy as np
import pytest

from app.neural_net import NeuralNetwork, relu


def test_shape_and_parameter_count():
    net = NeuralNetwork(35, 16, 7)
    assert net.shape == (35, 16, 7)
    # 35 x 16 weights + 16 biases into the hidden layer, 16 x 7 + 7 into the output layer.
    assert net.parameter_count == 35 * 16 + 16 + 16 * 7 + 7 == 695
    assert net.predict(np.zeros((4, 35))).shape == (4, 7)


def test_a_neuron_is_a_weighted_sum_through_relu():
    net = NeuralNetwork(2, 1, 1)
    net.W1[:] = [[2.0], [-1.0]]
    net.b1[:] = [0.5]
    net.W2[:] = [[3.0]]
    net.b2[:] = [1.0]
    # hidden: max(0, 2*1 - 1*2 + 0.5) = 0.5; output: 3 * 0.5 + 1 = 2.5
    assert net.predict(np.array([[1.0, 2.0]]))[0, 0] == pytest.approx(2.5)
    # The hidden neuron doesn't fire (2*0 - 1*3 + 0.5 < 0): only the output bias is left.
    assert net.predict(np.array([[0.0, 3.0]]))[0, 0] == pytest.approx(1.0)
    assert list(relu(np.array([-2.0, 0.0, 3.0]))) == [0.0, 0.0, 3.0]


def test_backpropagation_matches_the_numerical_gradient():
    """The chain rule's gradients agree with nudging each weight a tiny bit
    and measuring how the loss changes."""
    rng = np.random.default_rng(1)
    net = NeuralNetwork(5, 4, 3, seed=2)
    X, target = rng.normal(size=(6, 5)), rng.normal(size=(6, 3))
    _, grads = net.gradients(X, target)
    h = 1e-6
    for param, grad in zip([net.W1, net.b1, net.W2, net.b2], grads):
        numerical = np.zeros_like(param)
        for i in np.ndindex(param.shape):
            keep = param[i]
            param[i] = keep + h
            up = net.loss(net.predict(X), target)
            param[i] = keep - h
            down = net.loss(net.predict(X), target)
            param[i] = keep
            numerical[i] = (up - down) / (2 * h)
        assert np.allclose(grad, numerical, rtol=1e-5, atol=1e-8)


def test_it_learns_xor_which_needs_the_hidden_layer():
    """XOR can't be drawn with one straight line: no single neuron can learn
    it, but a hidden layer of ReLU neurons can."""
    X = np.array([[0, 0], [0, 1], [1, 0], [1, 1]], dtype=float)
    Y = np.array([[0], [1], [1], [0]], dtype=float)
    net = NeuralNetwork(2, 8, 1, seed=3)
    net.train(X, Y, epochs=3000, batch_size=4, learning_rate=0.01, weight_decay=0.0, seed=3)
    assert np.allclose(net.predict(X), Y, atol=0.1)


def test_it_learns_a_straight_line_function():
    rng = np.random.default_rng(4)
    X = rng.uniform(-1, 1, size=(400, 2))
    Y = (2 * X[:, 0] - 3 * X[:, 1] + 1)[:, None]
    net = NeuralNetwork(2, 16, 1, seed=4)
    result = net.train(X, Y, epochs=300, learning_rate=0.01, weight_decay=0.0, seed=4)
    assert result.train_loss < 0.01
    assert net.predict(np.array([[0.5, -0.5]]))[0, 0] == pytest.approx(3.5, abs=0.15)


def test_early_stopping_keeps_the_weights_that_did_best_on_validation():
    rng = np.random.default_rng(5)
    X, Xv = rng.normal(size=(40, 3)), rng.normal(size=(20, 3))
    Y, Yv = rng.normal(size=(40, 1)), rng.normal(size=(20, 1))   # pure noise: nothing to learn
    net = NeuralNetwork(3, 32, 1, seed=5)
    result = net.train(X, Y, Xv, Yv, epochs=2000, learning_rate=0.01, patience=20, seed=5)
    assert result.epochs_run < 2000                    # it stopped early
    assert result.epochs_run == result.best_epoch + 20
    assert result.validation_loss == pytest.approx(net.loss(net.predict(Xv), Yv))
    assert result.validation_loss == pytest.approx(min(v for _, v in result.history))


def test_the_same_seed_trains_the_same_network():
    rng = np.random.default_rng(6)
    X, Y = rng.normal(size=(50, 4)), rng.normal(size=(50, 2))
    a, b = NeuralNetwork(4, 6, 2, seed=9), NeuralNetwork(4, 6, 2, seed=9)
    a.train(X, Y, epochs=20, seed=1)
    b.train(X, Y, epochs=20, seed=1)
    assert np.array_equal(a.predict(X), b.predict(X))


def test_saving_and_loading_gives_the_same_network():
    rng = np.random.default_rng(7)
    net = NeuralNetwork(5, 3, 2, seed=1)
    net.train(rng.normal(size=(30, 5)), rng.normal(size=(30, 2)), epochs=5)
    saved = json.loads(json.dumps(net.to_dict()))     # through JSON, as in the database
    loaded = NeuralNetwork.from_dict(saved)
    X = rng.normal(size=(8, 5))
    assert np.array_equal(loaded.predict(X), net.predict(X))
    with pytest.raises(ValueError):
        NeuralNetwork.from_dict({**saved, "b2": [1.0]})
    with pytest.raises(ValueError):
        NeuralNetwork.from_dict({**saved, "b1": [float("nan")] * 3})


def test_bad_input_is_refused():
    net = NeuralNetwork(3, 2, 1)
    with pytest.raises(ValueError, match="3 columns"):
        net.predict(np.zeros((2, 4)))
    with pytest.raises(ValueError, match="finite"):
        net.predict(np.array([[1.0, np.inf, 0.0]]))
    with pytest.raises(ValueError, match="same number of rows"):
        net.train(np.zeros((3, 3)), np.zeros((2, 1)))
    with pytest.raises(ValueError):
        NeuralNetwork(0, 2, 1)
