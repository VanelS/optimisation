"""Le DATR fait tout ce que fait le CC&C (modifier le couple par lot, importer) et valide en plus."""

import pytest

from app.api import categorization_evaluations as api
from app.services import categorization_workflow as workflow


@pytest.mark.parametrize("profiles", [["ccc"], ["datr"], ["ccc", "datr"]])
def test_ccc_and_datr_may_edit_categories(profiles):
    api._require_category_editor({"sub": "u1", "profiles": profiles})


def test_a_user_without_an_evaluation_profile_may_not():
    with pytest.raises(workflow.ProfileRequired):
        api._require_category_editor({"sub": "u1", "profiles": []})
