#!/usr/bin/env python3
"""
Tests for bridge_installer.py - Safe bridge installation/removal.

Tests cover:
- Installation with rollback
- Uninstallation
- Status checking
- Safety mechanisms (backup, rollback)
"""

import json
import sys
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add source to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "src"))

from gms_helpers.bridge_installer import (
    BridgeInstaller,
    BridgeInstallError,
    install_bridge,
    uninstall_bridge,
    is_bridge_installed,
    get_bridge_status,
    BRIDGE_OBJECT_NAME,
    BRIDGE_SCRIPT_NAME,
    BRIDGE_FOLDER_NAME,
)
from gms_helpers.utils import load_json


class TestBridgeInstallerInit(unittest.TestCase):
    """Tests for BridgeInstaller initialization."""

    def test_init_with_valid_project(self):
        """Test initialization with valid project."""
        with tempfile.TemporaryDirectory() as temp_dir:
            # Create a minimal .yyp
            yyp_path = Path(temp_dir) / "test.yyp"
            yyp_path.write_text('{"name": "test", "resources": []}')

            installer = BridgeInstaller(Path(temp_dir))

            self.assertEqual(installer.project_root, Path(temp_dir).resolve())
            # Windows CI can hand us short paths (e.g. RUNNER~1) while Path.resolve()
            # expands to the long path (e.g. runneradmin). Compare canonical paths.
            self.assertEqual(installer.yyp_path.resolve(), yyp_path.resolve())

    def test_init_without_yyp(self):
        """Test initialization without .yyp file."""
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaises(BridgeInstallError):
                BridgeInstaller(Path(temp_dir))


class TestBridgeInstallerStatus(unittest.TestCase):
    """Tests for status checking."""

    def setUp(self):
        """Create a temporary project directory."""
        self.temp_dir = tempfile.mkdtemp()
        self.project_root = Path(self.temp_dir)

        # Create minimal .yyp
        self.yyp_path = self.project_root / "test.yyp"
        self.yyp_data = {
            "name": "test",
            "resources": [],
            "Folders": [],
        }
        self.yyp_path.write_text(json.dumps(self.yyp_data))

    def tearDown(self):
        """Clean up temporary directory."""
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_is_installed_false(self):
        """Test is_installed returns False when not installed."""
        installer = BridgeInstaller(self.project_root)

        self.assertFalse(installer.is_installed())

    def test_get_status_not_installed(self):
        """Test get_status when bridge not installed."""
        installer = BridgeInstaller(self.project_root)

        status = installer.get_status()

        self.assertFalse(status["installed"])
        self.assertFalse(status["object_exists"])
        self.assertFalse(status["script_exists"])
        self.assertFalse(status["registered_in_yyp"])


class TestBridgeInstallerEmbeddedFolders(unittest.TestCase):
    """Current project format: folders live only in the .yyp ``Folders`` array (no folders/ dir).

    Writing folders/__mcp.yy or a folder entry in ``resources`` makes GameMaker fail to load the
    project, so the installer must only append to ``Folders`` here.
    """

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.project_root = Path(self.temp_dir)
        (self.project_root / "objects").mkdir()
        (self.project_root / "scripts").mkdir()
        self.yyp_path = self.project_root / "test.yyp"
        self.yyp_path.write_text(
            json.dumps(
                {
                    "name": "test",
                    "resources": [],
                    "Folders": [
                        {
                            "$GMFolder": "",
                            "%Name": "Objects",
                            "folderPath": "folders/Objects.yy",
                            "name": "Objects",
                            "resourceType": "GMFolder",
                            "resourceVersion": "2.0",
                        }
                    ],
                }
            )
        )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_install_does_not_write_folder_file_or_folder_resource(self):
        result = BridgeInstaller(self.project_root).install()

        self.assertTrue(result["ok"])
        self.assertFalse((self.project_root / "folders").exists())

        yyp_data = load_json(self.yyp_path)
        resource_paths = [r.get("id", {}).get("path", "") for r in yyp_data["resources"]]
        self.assertFalse(any(p.startswith("folders/") for p in resource_paths))
        self.assertTrue(any(BRIDGE_OBJECT_NAME in p for p in resource_paths))
        self.assertTrue(any(BRIDGE_SCRIPT_NAME in p for p in resource_paths))
        # The folder is still registered where GameMaker expects it.
        self.assertTrue(any("__mcp" in f.get("folderPath", "") for f in yyp_data["Folders"]))

    def test_status_reports_folder_from_yyp_and_uninstall_cleans_up(self):
        installer = BridgeInstaller(self.project_root)
        installer.install()

        status = installer.get_status()
        self.assertTrue(status["installed"])
        self.assertTrue(status["folder_exists"])
        self.assertEqual(status["issues"], [])

        self.assertTrue(installer.uninstall()["ok"])
        yyp_data = load_json(self.yyp_path)
        self.assertFalse(any("__mcp" in f.get("folderPath", "") for f in yyp_data["Folders"]))
        self.assertFalse(any("__mcp" in r.get("id", {}).get("path", "") for r in yyp_data["resources"]))


class TestBridgeInstallerInstall(unittest.TestCase):
    """Tests for bridge installation."""

    def setUp(self):
        """Create a temporary project directory."""
        self.temp_dir = tempfile.mkdtemp()
        self.project_root = Path(self.temp_dir)

        # Create necessary directories
        (self.project_root / "objects").mkdir()
        (self.project_root / "scripts").mkdir()
        (self.project_root / "folders").mkdir()

        # Create minimal .yyp
        self.yyp_path = self.project_root / "test.yyp"
        self.yyp_data = {
            "name": "test",
            "resources": [],
            "Folders": [],
        }
        self.yyp_path.write_text(json.dumps(self.yyp_data))

    def tearDown(self):
        """Clean up temporary directory."""
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_install_creates_files(self):
        """Test that installation creates the necessary files."""
        installer = BridgeInstaller(self.project_root)

        result = installer.install()

        self.assertTrue(result["ok"])

        # Check object was created
        object_dir = self.project_root / "objects" / BRIDGE_OBJECT_NAME
        self.assertTrue(object_dir.exists())
        self.assertTrue((object_dir / f"{BRIDGE_OBJECT_NAME}.yy").exists())
        self.assertTrue((object_dir / "Create_0.gml").exists())

        # Check script was created
        script_dir = self.project_root / "scripts" / BRIDGE_SCRIPT_NAME
        self.assertTrue(script_dir.exists())
        self.assertTrue((script_dir / f"{BRIDGE_SCRIPT_NAME}.yy").exists())
        self.assertTrue((script_dir / f"{BRIDGE_SCRIPT_NAME}.gml").exists())

    def test_install_updates_yyp(self):
        """Test that installation updates the .yyp file."""
        installer = BridgeInstaller(self.project_root)

        installer.install()

        # Read updated .yyp (use load_json which handles trailing commas)
        yyp_data = load_json(self.yyp_path)

        # Check resources were added
        resource_paths = [r.get("id", {}).get("path", "") for r in yyp_data["resources"]]
        self.assertTrue(any(BRIDGE_OBJECT_NAME in p for p in resource_paths))
        self.assertTrue(any(BRIDGE_SCRIPT_NAME in p for p in resource_paths))

    def test_install_idempotent(self):
        """Test that installing twice returns already_installed."""
        installer = BridgeInstaller(self.project_root)

        result1 = installer.install()
        result2 = installer.install()

        self.assertTrue(result1["ok"])
        self.assertTrue(result2["ok"])
        self.assertTrue(result2.get("already_installed", False))

    def test_install_creates_backup(self):
        """Test that installation creates a backup."""
        installer = BridgeInstaller(self.project_root)

        # Install - backup should be created and then cleaned up on success
        installer.install()

        # No backup should remain after successful install
        backups = list(self.project_root.glob("*.mcp_backup*"))
        self.assertEqual(len(backups), 0)


class TestBridgeInstallerUninstall(unittest.TestCase):
    """Tests for bridge uninstallation."""

    def setUp(self):
        """Create a temporary project with bridge installed."""
        self.temp_dir = tempfile.mkdtemp()
        self.project_root = Path(self.temp_dir)

        # Create necessary directories
        (self.project_root / "objects").mkdir()
        (self.project_root / "scripts").mkdir()
        (self.project_root / "folders").mkdir()
        (self.project_root / "rooms").mkdir()
        (self.project_root / "rooms" / "r_test").mkdir()

        self.bridge_instance_id = "inst_bridge_cleanup_test"
        self.room_path = self.project_root / "rooms" / "r_test" / "r_test.yy"
        self.room_creation_code = self.project_root / "rooms" / "r_test" / f"{self.bridge_instance_id}.gml"

        room_data = {
            "name": "r_test",
            "instanceCreationOrder": [
                {"name": self.bridge_instance_id, "path": "rooms/r_test/r_test.yy"},
            ],
            "layers": [
                {
                    "name": "Instances",
                    "resourceType": "GMRInstanceLayer",
                    "instances": [
                        {
                            "name": self.bridge_instance_id,
                            "%Name": self.bridge_instance_id,
                            "objectId": {
                                "name": BRIDGE_OBJECT_NAME,
                                "path": f"objects/{BRIDGE_OBJECT_NAME}/{BRIDGE_OBJECT_NAME}.yy",
                            },
                        },
                    ],
                },
            ],
        }
        self.room_path.write_text(json.dumps(room_data))
        self.room_creation_code.write_text("// bridge creation code")

        # Create minimal .yyp
        self.yyp_path = self.project_root / "test.yyp"
        self.yyp_data = {
            "name": "test",
            "resources": [
                {"id": {"name": "r_test", "path": "rooms/r_test/r_test.yy"}},
            ],
            "Folders": [],
        }
        self.yyp_path.write_text(json.dumps(self.yyp_data))

        # Install bridge
        installer = BridgeInstaller(self.project_root)
        installer.install()

    def tearDown(self):
        """Clean up temporary directory."""
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_uninstall_removes_files(self):
        """Test that uninstallation removes bridge files."""
        installer = BridgeInstaller(self.project_root)

        result = installer.uninstall()

        self.assertTrue(result["ok"])

        # Check object was removed
        object_dir = self.project_root / "objects" / BRIDGE_OBJECT_NAME
        self.assertFalse(object_dir.exists())

        # Check script was removed
        script_dir = self.project_root / "scripts" / BRIDGE_SCRIPT_NAME
        self.assertFalse(script_dir.exists())

    def test_uninstall_updates_yyp(self):
        """Test that uninstallation updates .yyp."""
        installer = BridgeInstaller(self.project_root)

        installer.uninstall()

        # Read updated .yyp (use load_json which handles trailing commas)
        yyp_data = load_json(self.yyp_path)

        # Check resources were removed
        resource_paths = [r.get("id", {}).get("path", "") for r in yyp_data["resources"]]
        self.assertFalse(any("__mcp" in p for p in resource_paths))

    def test_uninstall_not_installed(self):
        """Test uninstalling when not installed."""
        installer = BridgeInstaller(self.project_root)

        # First uninstall
        installer.uninstall()

        # Second uninstall should return already_uninstalled
        result = installer.uninstall()

        self.assertTrue(result["ok"])
        self.assertTrue(result.get("already_uninstalled", False))

    def test_uninstall_removes_bridge_instances_from_rooms(self):
        """Test uninstall removes bridge instances and creation-order refs from rooms."""
        installer = BridgeInstaller(self.project_root)
        result = installer.uninstall()

        self.assertTrue(result["ok"])
        self.assertGreaterEqual(result.get("rooms_cleaned", 0), 1)
        self.assertGreaterEqual(result.get("instances_removed", 0), 1)

        room_data = load_json(self.room_path)
        layers = room_data.get("layers", [])

        room_instances = []
        for layer in layers:
            if isinstance(layer, dict):
                room_instances.extend(layer.get("instances", []))

        self.assertFalse(
            any(
                isinstance(inst, dict)
                and isinstance(inst.get("objectId"), dict)
                and inst["objectId"].get("name") == BRIDGE_OBJECT_NAME
                for inst in room_instances
            )
        )

        creation_order = room_data.get("instanceCreationOrder", [])
        self.assertFalse(
            any(
                (entry == self.bridge_instance_id)
                or (isinstance(entry, dict) and entry.get("name") == self.bridge_instance_id)
                for entry in creation_order
            )
        )
        self.assertFalse(self.room_creation_code.exists())


class TestBridgeInstallerConvenience(unittest.TestCase):
    """Tests for convenience functions."""

    def setUp(self):
        """Create a temporary project directory."""
        self.temp_dir = tempfile.mkdtemp()
        self.project_root = Path(self.temp_dir)

        # Create necessary directories
        (self.project_root / "objects").mkdir()
        (self.project_root / "scripts").mkdir()
        (self.project_root / "folders").mkdir()

        # Create minimal .yyp
        yyp_path = self.project_root / "test.yyp"
        yyp_data = {"name": "test", "resources": [], "Folders": []}
        yyp_path.write_text(json.dumps(yyp_data))

    def tearDown(self):
        """Clean up temporary directory."""
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_install_bridge_function(self):
        """Test install_bridge convenience function."""
        result = install_bridge(str(self.project_root))

        self.assertTrue(result["ok"])

    def test_uninstall_bridge_function(self):
        """Test uninstall_bridge convenience function."""
        install_bridge(str(self.project_root))
        result = uninstall_bridge(str(self.project_root))

        self.assertTrue(result["ok"])

    def test_is_bridge_installed_function(self):
        """Test is_bridge_installed convenience function."""
        self.assertFalse(is_bridge_installed(str(self.project_root)))

        install_bridge(str(self.project_root))

        self.assertTrue(is_bridge_installed(str(self.project_root)))

    def test_get_bridge_status_function(self):
        """Test get_bridge_status convenience function."""
        status = get_bridge_status(str(self.project_root))

        self.assertFalse(status["installed"])

        install_bridge(str(self.project_root))

        status = get_bridge_status(str(self.project_root))
        self.assertTrue(status["installed"])


class TestBridgeInstallerGMLContent(unittest.TestCase):
    """Tests for generated GML content."""

    def setUp(self):
        """Create a temporary project and install bridge."""
        self.temp_dir = tempfile.mkdtemp()
        self.project_root = Path(self.temp_dir)

        (self.project_root / "objects").mkdir()
        (self.project_root / "scripts").mkdir()
        (self.project_root / "folders").mkdir()

        yyp_path = self.project_root / "test.yyp"
        yyp_data = {"name": "test", "resources": [], "Folders": []}
        yyp_path.write_text(json.dumps(yyp_data))

        installer = BridgeInstaller(self.project_root)
        installer.install()

    def tearDown(self):
        """Clean up temporary directory."""
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_create_event_contains_connection(self):
        """Test Create_0.gml contains connection code."""
        create_gml = self.project_root / "objects" / BRIDGE_OBJECT_NAME / "Create_0.gml"
        content = create_gml.read_text()

        self.assertIn("network_create_socket", content)
        self.assertIn("network_connect_raw", content)
        self.assertIn("127.0.0.1", content)

    def test_create_event_reads_port_from_environment(self):
        """Test Create_0.gml reads GMR_BRIDGE_PORT and falls back to the installer port."""
        create_gml = self.project_root / "objects" / BRIDGE_OBJECT_NAME / "Create_0.gml"
        content = create_gml.read_text()

        self.assertIn("global.__mcp_port = 6502;", content)
        self.assertIn('var _p = environment_get_variable("GMR_BRIDGE_PORT");', content)
        self.assertIn('if (_p != "") global.__mcp_port = real(_p);', content)
        self.assertLess(
            content.index("global.__mcp_port = 6502;"),
            content.index("GMR_BRIDGE_PORT"),
        )

    def test_async_event_contains_command_handler(self):
        """Test Other_68.gml contains command handling."""
        async_gml = self.project_root / "objects" / BRIDGE_OBJECT_NAME / "Other_68.gml"
        content = async_gml.read_text()

        self.assertIn("__mcp_execute_command", content)
        self.assertIn("ping", content)
        self.assertIn("goto_room", content)
        self.assertIn("spawn", content)

    def test_async_event_contains_guarded_inst_call(self):
        """Test Other_68.gml ships inst_call, guarded so a throw cannot hang the game."""
        async_gml = self.project_root / "objects" / BRIDGE_OBJECT_NAME / "Other_68.gml"
        content = async_gml.read_text()

        self.assertIn('case "inst_call":', content)
        self.assertLess(content.index('case "inst_call":'), content.index("default:"))
        self.assertIn("string_split(_parts[2]", content)
        self.assertIn("method_call(_fn, _args)", content)
        self.assertIn('return "ERROR:" + __mcp_err(_ex);', content)

    def test_async_event_contains_inspection_commands(self):
        """Test Other_68.gml ships inst_get/inst_set/inst_nth/layer/mouse commands before the default case."""
        content = (self.project_root / "objects" / BRIDGE_OBJECT_NAME / "Other_68.gml").read_text()
        default_pos = content.index("default:")

        for command in ("inst_get", "inst_set", "inst_nth", "layer_list", "layer_vis", "mouse_set", "mouse_off"):
            marker = f'case "{command}":'
            self.assertIn(marker, content)
            self.assertLess(content.index(marker), default_pos)

        # dotted paths and array indexes are walked, never silently ignored
        self.assertIn("function __mcp_walk(", content)
        self.assertIn("instance_find(_o, _nth)", content)
        self.assertIn('return "ERROR:No " + _name + " in " + _parts[2];', content)
        self.assertIn("layer_set_visible(_parts[1]", content)

    def test_mouse_override_helpers_and_release(self):
        """Test the fake mouse is read via script helpers and cleared on mouse_off and destroy."""
        script = (self.project_root / "scripts" / BRIDGE_SCRIPT_NAME / f"{BRIDGE_SCRIPT_NAME}.gml").read_text()
        self.assertIn("function __mcp_mouse_gui_x(", script)
        self.assertIn("function __mcp_mouse_gui_y(", script)
        destroy = (self.project_root / "objects" / BRIDGE_OBJECT_NAME / "Destroy_0.gml").read_text()
        self.assertIn("global.__mcp_mouse = undefined;", destroy)

    def test_script_contains_log_function(self):
        """Test __mcp_log.gml contains logging function."""
        script_gml = self.project_root / "scripts" / BRIDGE_SCRIPT_NAME / f"{BRIDGE_SCRIPT_NAME}.gml"
        content = script_gml.read_text()

        self.assertIn("function __mcp_log", content)
        self.assertIn("show_debug_message", content)
        self.assertIn("network_send_raw", content)

    def test_object_is_persistent(self):
        """Test that bridge object is marked persistent."""
        object_yy = self.project_root / "objects" / BRIDGE_OBJECT_NAME / f"{BRIDGE_OBJECT_NAME}.yy"

        data = load_json(object_yy)

        self.assertTrue(data.get("persistent", False))

    def test_object_is_invisible(self):
        """Test that bridge object is invisible."""
        object_yy = self.project_root / "objects" / BRIDGE_OBJECT_NAME / f"{BRIDGE_OBJECT_NAME}.yy"

        data = load_json(object_yy)

        self.assertFalse(data.get("visible", True))


if __name__ == "__main__":
    unittest.main()
