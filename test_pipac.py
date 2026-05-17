import unittest
from unittest.mock import MagicMock, mock_open, patch, ANY
import os
import sys
import configparser
import subprocess

from pipac import (
    parse_package_lists,
    get_package_manager,
    get_lists,
    install_packages,
    mark_as_deps,
    mark_as_explicit,
    remove_orphans,
)

class TestPipac(unittest.TestCase):

    def test_parse_package_lists(self):
        # Create mock file content
        mock_content = """
        package1
        package2 # a comment
        &optional-package
        """
        
        with patch('builtins.open', mock_open(read_data=mock_content)):
            regular_packages, optional_packages = parse_package_lists(['dummy_path.txt'])

        self.assertIn('package1', regular_packages)
        self.assertIn('package2', regular_packages)
        self.assertIn('optional-package', optional_packages)
        self.assertEqual(len(regular_packages), 2)
        self.assertEqual(len(optional_packages), 1)

    def test_parse_package_lists_empty_file(self):
        with patch('builtins.open', mock_open(read_data='')):
            regular_packages, optional_packages = parse_package_lists(['empty.txt'])
        self.assertEqual(regular_packages, set())
        self.assertEqual(optional_packages, set())

    def test_parse_package_lists_only_comments(self):
        mock_content = '''
        # This is a comment
        * another comment
        ; and another one
        '''
        with patch('builtins.open', mock_open(read_data=mock_content)):
            regular_packages, optional_packages = parse_package_lists(['comments.txt'])
        self.assertEqual(regular_packages, set())
        self.assertEqual(optional_packages, set())

    # --- Tests for get_package_manager ---

    @patch('subprocess.run')
    def test_get_package_manager_yay(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)
        pm = get_package_manager()
        self.assertEqual(pm, "yay")
        mock_run.assert_called_with(["which", "yay"], capture_output=True)

    @patch('subprocess.run')
    def test_get_package_manager_paru(self, mock_run):
        mock_run.side_effect = [
            MagicMock(returncode=1),  # which yay
            MagicMock(returncode=0)   # which paru
        ]
        pm = get_package_manager()
        self.assertEqual(pm, "paru")
        self.assertEqual(mock_run.call_count, 2)

    @patch('subprocess.run')
    def test_get_package_manager_pacman(self, mock_run):
        mock_run.side_effect = [
            MagicMock(returncode=1),  # which yay
            MagicMock(returncode=1),  # which paru
            MagicMock(returncode=0)   # which pacman
        ]
        pm = get_package_manager()
        self.assertEqual(pm, "sudo pacman")
        self.assertEqual(mock_run.call_count, 3)

    @patch('subprocess.run')
    def test_get_package_manager_from_config(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)
        config = configparser.ConfigParser()
        config.add_section('default')
        config.set('default', 'package_manager', 'my_pm')
        pm = get_package_manager(config)
        self.assertEqual(pm, 'my_pm')
        mock_run.assert_called_with(["which", 'my_pm'], capture_output=True)

    @patch('subprocess.run')
    def test_get_package_manager_not_found(self, mock_run):
        mock_run.return_value = MagicMock(returncode=1)
        with self.assertRaises(SystemError):
            get_package_manager()

    # --- Tests for get_lists ---
    
    @patch('os.makedirs')
    @patch('os.path.exists')
    def test_get_lists_default(self, mock_exists, mock_makedirs):
        mock_exists.return_value = False
        config = configparser.ConfigParser()
        lists = get_lists(config)
        self.assertEqual(lists, [])

    # --- Tests for install_packages ---
    
    @patch('subprocess.run')
    def test_install_packages(self, mock_run):
        packages = {'pkg1', 'pkg2'}
        install_packages('yay', packages)
        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        self.assertIn('yay', args)
        self.assertIn('-S', args)
        self.assertIn('pkg1', args)
        self.assertIn('pkg2', args)

    # --- Tests for operations ---

    @patch('pipac.confirm_operation', return_value=True)
    @patch('subprocess.run')
    def test_mark_as_deps(self, mock_run, mock_confirm):
        packages = {'pkg1'}
        mark_as_deps('yay', packages)
        mock_run.assert_called_once()
        self.assertIn('--asdeps', mock_run.call_args[0][0])

    @patch('pipac.confirm_operation', return_value=True)
    @patch('subprocess.run')
    def test_mark_as_explicit(self, mock_run, mock_confirm):
        packages = {'pkg1'}
        mark_as_explicit('yay', packages)
        mock_run.assert_called_once()
        self.assertIn('--asexplicit', mock_run.call_args[0][0])

    @patch('subprocess.run')
    def test_remove_orphans_yay(self, mock_run):
        remove_orphans('yay')
        mock_run.assert_called_with(['yay', '-Yc'], check=False)

    @patch('builtins.input', return_value='y')
    @patch('os.makedirs')
    @patch('builtins.open', new_callable=mock_open)
    @patch('pipac.get_installed_packages', return_value=({'pkg1', 'pkg2'}, set()))
    def test_main_create_default_list(self, mock_get_packages, mock_open_file, mock_makedirs, mock_input):
        from pipac import main
        # We need to mock args because main calls parser.parse_args()
        with patch('argparse.ArgumentParser.parse_args', return_value=MagicMock(new=True, install=False, prune=False, orphans=False, package_lists=[])):
            with self.assertRaises(SystemExit) as cm:
                main()
            self.assertEqual(cm.exception.code, 0)
            
            # Verify the write call on the file handle
            handle = mock_open_file()
            handle.write.assert_called_once_with("pkg1\npkg2")

if __name__ == '__main__':
    unittest.main()
