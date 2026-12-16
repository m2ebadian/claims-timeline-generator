import copy
import json
import unittest
from pathlib import Path
from unittest import mock

from scripts import update_azure_images as deploy


def app(ready="new", state="Succeeded"):
    return {"properties": {
        "provisioningState": state,
        "latestRevisionName": "api--deploy-aaaaaaaaaaaa",
        "latestReadyRevisionName": "api--deploy-aaaaaaaaaaaa" if ready == "new" else ready,
        "configuration": {"secrets": [{"name": "ocr-key"}], "ingress": {"external": False}},
        "template": {
            "revisionSuffix": "previous",
            "containers": [{"name": "api", "image": "old", "env": [
                {"name": "AZURE_DOCINTEL_KEY", "secretRef": "ocr-key"}],
                "volumeMounts": [{"volumeName": "cases", "mountPath": "/app/storage"}]}],
            "volumes": [{"name": "cases", "storageType": "AzureFile", "storageName": "cases"}],
            "scale": {"minReplicas": 1, "maxReplicas": 1},
        },
    }}


class AzureImageUpdateTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(deploy, "uuid4", return_value=mock.Mock(hex="a" * 32))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_patch_only_changes_image_and_preserves_settings_and_mounts(self):
        original = app()
        submitted = []
        paths = []

        def azure(*args):
            if "patch" in args:
                path = Path(args[args.index("--body") + 1][1:])
                paths.append(path)
                submitted.append(json.loads(path.read_text()))
                return None
            return copy.deepcopy(original)

        with mock.patch.object(deploy, "azure", side_effect=azure):
            deploy.deploy_app("subscription", "group", "api", "registry/image:commit")
        expected = copy.deepcopy(original["properties"]["template"])
        expected["revisionSuffix"] = "deploy-aaaaaaaaaaaa"
        expected["containers"][0]["image"] = "registry/image:commit"
        self.assertEqual(submitted, [{"properties": {"template": expected}}])
        self.assertTrue(all(not path.exists() for path in paths))

    def test_previous_ready_revision_does_not_count_as_new_revision_ready(self):
        with mock.patch.object(deploy, "azure", side_effect=[app(), None, app("old"), app()]), \
                mock.patch.object(deploy.time, "sleep") as sleep:
            deploy.deploy_app("subscription", "group", "api", "registry/image:commit")
        sleep.assert_called_once_with(5)

    def test_failed_revision_stops_deployment(self):
        with mock.patch.object(deploy, "azure", side_effect=[app(), None, app(state="Failed")]):
            with self.assertRaisesRegex(RuntimeError, "deployment Failed"):
                deploy.deploy_app("subscription", "group", "api", "registry/image:commit")

    def test_unready_revision_has_bounded_polling(self):
        with mock.patch.object(deploy, "azure", side_effect=[app(), None] + [app("old")] * 60), \
                mock.patch.object(deploy.time, "sleep") as sleep:
            with self.assertRaises(TimeoutError):
                deploy.deploy_app("subscription", "group", "api", "registry/image:commit")
        self.assertEqual(sleep.call_count, 59)

    def test_old_successful_revision_is_not_accepted_after_patch(self):
        stale = app("previous")
        stale["properties"]["latestRevisionName"] = "previous"
        with mock.patch.object(deploy, "azure", side_effect=[app(), None, stale, app()]), \
                mock.patch.object(deploy.time, "sleep") as sleep:
            deploy.deploy_app("subscription", "group", "api", "registry/image:commit")
        sleep.assert_called_once_with(5)

    def test_retry_of_same_image_uses_another_revision_suffix(self):
        submitted = []
        def azure(*args):
            if "patch" in args:
                path = Path(args[args.index("--body") + 1][1:])
                submitted.append(json.loads(path.read_text())["properties"]["template"]["revisionSuffix"])
                return None
            result = app()
            if submitted:
                revision = "api--" + submitted[-1]
                result["properties"]["latestRevisionName"] = revision
                result["properties"]["latestReadyRevisionName"] = revision
            return result
        with mock.patch.object(deploy, "azure", side_effect=azure), \
                mock.patch.object(deploy, "uuid4", side_effect=[mock.Mock(hex="a" * 32), mock.Mock(hex="b" * 32)]):
            for _ in range(2):
                deploy.deploy_app("subscription", "group", "api", "registry/image:commit")
        self.assertEqual(len(set(submitted)), 2)
        self.assertNotIn("previous", submitted)
