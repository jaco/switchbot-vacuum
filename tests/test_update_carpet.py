import unittest

from .test_combo_map_edit import edit, frame, map_archive


class UpdateCarpetTest(unittest.TestCase):
    def setUp(self):
        self.markers = {
            "version": 2,
            "data": [
                {"id": "other", "type": "pose", "name": "pose", "geometry": [1, 2, 3]},
                {
                    "id": "BLACK_CARPET_000",
                    "type": "polygon",
                    "name": edit.DARK_CARPET_NAME,
                    "geometry": [1, 1, 2, 1, 2, 2, 1, 2],
                    "extra": {"keep": True},
                },
            ],
        }

    def test_update_preserves_id_metadata_and_other_markers(self):
        result = edit.update_dark_carpet(
            self.markers, frame(), "BLACK_CARPET_000", (10, 20, 40, 60)
        )
        self.assertEqual(result["data"][0], self.markers["data"][0])
        self.assertEqual(result["data"][1]["id"], "BLACK_CARPET_000")
        self.assertEqual(result["data"][1]["extra"], {"keep": True})
        self.assertNotEqual(result["data"][1]["geometry"], self.markers["data"][1]["geometry"])
        self.assertEqual(self.markers["data"][1]["geometry"], [1, 1, 2, 1, 2, 2, 1, 2])
        expected = edit.rectangle_to_world(frame(), 10, 20, 40, 60)
        self.assertEqual(result["data"][1]["geometry"], [v for p in expected for v in p])

    def test_rejects_missing_other_duplicate_and_invalid_bounds(self):
        for ident in ("missing", "other", ""):
            with self.assertRaises(ValueError):
                edit.update_dark_carpet(self.markers, frame(), ident, (10, 20, 40, 60))
        self.markers["data"].append(self.markers["data"][1].copy())
        with self.assertRaises(ValueError):
            edit.update_dark_carpet(self.markers, frame(), "BLACK_CARPET_000", (10, 20, 40, 60))
        self.markers["data"].pop()
        with self.assertRaises(ValueError):
            edit.update_dark_carpet(self.markers, frame(), "BLACK_CARPET_000", (40, 20, 10, 60))

    def test_prepare_update_and_reject_mixed_operations(self):
        result = edit.prepare_carpet_edit(
            map_archive(), "map", update_id="BLACK_CARPET_000", bounds=(10, 20, 40, 60)
        )
        self.assertEqual(result["data"][1]["id"], "BLACK_CARPET_000")
        for kwargs in (
            {"update_id": "BLACK_CARPET_000"},
            {"remove_id": "BLACK_CARPET_000", "bounds": (1, 2, 3, 4)},
            {"remove_id": "BLACK_CARPET_000", "update_id": "BLACK_CARPET_000"},
        ):
            with self.assertRaises(ValueError):
                edit.prepare_carpet_edit(map_archive(), "map", **kwargs)

    def test_light_update_preserves_metadata_and_rejects_dark(self):
        light = {
            "id": "CARPET_000",
            "type": "polygon",
            "name": edit.LIGHT_CARPET_NAME,
            "geometry": [1, 1, 2, 1, 2, 2, 1, 2],
            "extra": {"keep": True},
        }
        self.markers["data"].append(light)
        result = edit.update_carpet(
            self.markers, frame(), "CARPET_000", (10, 20, 40, 60), edit.LIGHT_CARPET_NAME
        )
        self.assertEqual(result["data"][:2], self.markers["data"][:2])
        self.assertEqual(result["data"][2]["extra"], {"keep": True})
        self.assertNotEqual(result["data"][2]["geometry"], light["geometry"])
        with self.assertRaises(ValueError):
            edit.update_carpet(
                self.markers, frame(), "BLACK_CARPET_000", (10, 20, 40, 60), edit.LIGHT_CARPET_NAME
            )

    def test_light_create_and_id_collision(self):
        markers = {"data": [{"id": "CARPET_000"}, {"id": "BLACK_CARPET_000"}]}
        self.assertEqual(edit.next_light_carpet_id(markers), "CARPET_001")
        self.assertEqual(edit.next_dark_carpet_id(markers), "BLACK_CARPET_001")
        result = edit.prepare_carpet_edit(
            map_archive(), "map", carpet_type="light", bounds=(10, 20, 40, 60)
        )
        self.assertEqual(result["data"][-1]["name"], edit.LIGHT_CARPET_NAME)
        self.assertEqual(result["data"][-1]["id"], "CARPET_001")
        self.assertEqual(edit.carpet_areas(map_archive(), "map")[0]["name"], "dark")
        with self.assertRaises(ValueError):
            edit.prepare_carpet_edit(
                map_archive(), "map", carpet_type="unknown", bounds=(1, 2, 3, 4)
            )
