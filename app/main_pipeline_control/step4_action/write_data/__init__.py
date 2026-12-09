"""Sinks : destinations des résultats de contrôle."""

from app.main_pipeline_control.step4_action.write_data.sinks import ControlResultPayload, FakeResultSink, ResultSink, SendReceipt

__all__ = ["ControlResultPayload", "FakeResultSink", "ResultSink", "SendReceipt"]
