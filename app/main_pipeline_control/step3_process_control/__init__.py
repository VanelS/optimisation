"""Le JUGE : application des règles métier. Module PUR.

Aucun LLM, aucun réseau, aucun I/O disque, aucune horloge. C'est ce qui fait que la
suite de tests du composant qui décide « ko » tourne hors ligne en quelques
secondes.
"""

from app.main_pipeline_control.step3_process_control.dispositions import attach_dispositions, count_statuses
from app.main_pipeline_control.step3_process_control.rules import MissingColumnError, apply_control

__all__ = ["MissingColumnError", "apply_control", "attach_dispositions", "count_statuses"]
