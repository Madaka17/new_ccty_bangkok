"""Per-class confidence: the base threshold (conf_threshold) is the floor for classes 1 and 3, so they have no entry."""
import pytest
import torch

from backend.vision.yolo_detector import VehicleDetectorYOLO11x as Detector


def test_classes_1_and_3_have_no_own_threshold():
    assert 1 not in Detector.CLASS_CONF and 3 not in Detector.CLASS_CONF


def test_class_3_is_cut_by_the_base_threshold():
    rows = torch.tensor([[0, 0, 10, 10, 0.12, 3.0], [0, 0, 10, 10, 0.16, 3.0]])
    kept = Detector._confident(rows, 0.15, Detector.CLASS_CONF)
    assert kept[:, 4].tolist() == pytest.approx([0.16], abs=1e-6)
