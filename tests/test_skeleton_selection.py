import ast
import contextlib
import io
import os
import struct
import tempfile
import time
import types
import unittest
from collections import namedtuple
from pathlib import Path

from support import PLUGIN
import inc_nd_skeleton as skeleton


SENTINEL = skeleton.ITEM_SENTINEL


def skeleton_pak(skeleton_id, magic=2685, item_offset=0x400, sentinel=SENTINEL):
    """Smallest pak whose tables lead to a JOINT_HIERARCHY item."""
    data = bytearray(item_offset + 0x200)
    struct.pack_into('<6I', data, 0, magic, 64, 0, 0x100, 2, 0x40)
    struct.pack_into('<3I', data, 0x40, 0x80, 0x200, 0)
    struct.pack_into('<3I', data, 0x4C, item_offset, 0x200, 0)
    login = 0x80 + 0x100
    struct.pack_into('<I', data, login + 32, sentinel)
    struct.pack_into('<I', data, login + 48, 2)
    struct.pack_into('<4I', data, login + 56, 0, 0x20, 1, 0x10)
    item = item_offset + 0x10
    if magic == 2685:
        struct.pack_into('<Q', data, item + 32, skeleton.JOINT_HIERARCHY)
    else:
        struct.pack_into('<Q', data, item + 8, 0x100)
        data[item_offset + 0x100:item_offset + 0x110] = b'JOINT_HIERARCHY\0'
    struct.pack_into('<I', data, item + 0x34, skeleton_id)
    return bytes(data)


class SkeletonIdTests(unittest.TestCase):
    def test_id_is_found_past_the_first_128_kilobytes(self):
        data = skeleton_pak(0x1AE94937, item_offset=0x40000)
        self.assertEqual(skeleton.readSkeletonId(io.BytesIO(data)), 0x1AE94937)

    def test_part_ii_items_are_recognised_by_type_name(self):
        data = skeleton_pak(0x541E34CC, magic=2681)
        self.assertEqual(skeleton.readSkeletonId(io.BytesIO(data)), 0x541E34CC)

    def test_older_layouts_and_other_files_have_no_id(self):
        self.assertIsNone(skeleton.readSkeletonId(io.BytesIO(skeleton_pak(1, magic=2681, sentinel=0))))
        self.assertIsNone(skeleton.readSkeletonId(io.BytesIO(b'not a pak file at all......')))

    def test_truncated_tables_are_reported(self):
        with self.assertRaises(ValueError):
            skeleton.readSkeletonId(io.BytesIO(skeleton_pak(1)[:0x1B0]))


def plugin_nodes(*names):
    source = PLUGIN / 'fmt_nd_pak.py'
    tree = ast.parse(source.read_text(encoding='utf-8'))
    nodes = [node for node in tree.body if getattr(node, 'name', None) in names]
    assert len(nodes) == len(names), names
    return compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec')


class SelectionFixture(unittest.TestCase):
    PAKS = {'TLOUP1': {'ellie-skel.pak': 0xAA644C88, 't1x-ellie-skel.pak': 0x1AE94937, 'npc-skel.pak': 0x398B1112},
            'TLOU2': {'abby-skel.pak': 0x74EE4562}}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.games = ['U4', 'TLL', 'TLOUP1', 'TLOU2']
        self.roots = {game: os.path.join(temporary.name, game) + os.sep for game in self.games}
        for game, paks in self.PAKS.items():
            folder = Path(self.roots[game]) / 'actor97'
            folder.mkdir(parents=True)
            for name, skeleton_id in paks.items():
                (folder / name).write_bytes(skeleton_pak(skeleton_id, 2685 if game == 'TLOUP1' else 2681))
        self.opened = []

        def recording_open(path, mode):
            self.opened.append(os.path.basename(path))
            return open(path, mode)

        self.names = {
            'os': os, 'struct': struct, 'time': time, 'inc_nd_skeleton': skeleton, 'open': recording_open,
            '_skelPakIdCache': {}, 'BaseDirectories': self.roots, 'gamesList': self.games, 'HaveAnimSupport': True,
        }
        exec(plugin_nodes('_skelPakId', '_guessSkelByName', '_findSkelPakById', '_mainAnimSkeletonId',
                          '_buildBaseSkeletons', '_scanSkelFiles'), self.names)
        self.names['skelFiles'] = {game: self.names['_scanSkelFiles'](self.roots[game]) for game in self.games}
        self.names['baseSkeletons'] = {game: self.names['_buildBaseSkeletons'](files)
                                       for game, files in self.names['skelFiles'].items()}

    def path(self, game, name):
        return os.path.join(self.roots[game], 'actor97', name)


class FindSkeletonTests(SelectionFixture):
    def find(self, *arguments):
        return self.names['_findSkelPakById'](*arguments)

    def test_id_overrides_a_misleading_filename(self):
        # The name hint prefers t1x-ellie-skel, whose joints are shifted.
        self.assertEqual(self.names['_guessSkelByName']('ellie-farm-body.pak', 'TLOUP1'),
                         os.path.join('actor97', 't1x-ellie-skel.pak'))
        self.assertEqual(self.find(0xAA644C88, 'TLOUP1', 'ellie-farm-body.pak'), self.path('TLOUP1', 'ellie-skel.pak'))

    def test_a_correct_hint_opens_only_one_file(self):
        self.assertEqual(self.find(0x1AE94937, 'TLOUP1', 'ellie-costume-01-torso.pak'),
                         self.path('TLOUP1', 't1x-ellie-skel.pak'))
        self.assertEqual(self.opened, ['t1x-ellie-skel.pak'])

    def test_part_ii_model_can_use_the_exact_part_i_skeleton(self):
        self.assertEqual(self.find(0xAA644C88, 'TLOU2', 'ellie-farm-body.pak'), self.path('TLOUP1', 'ellie-skel.pak'))

    def test_unknown_ids_are_not_replaced_by_a_guess(self):
        self.assertIsNone(self.find(0x12345678, 'TLOUP1', 'ellie-costume-01-torso.pak'))
        self.assertIsNone(self.find(None, 'TLOUP1', 'ellie-costume-01-torso.pak'))

    def test_animation_target_is_the_most_common_skeleton(self):
        clips = [types.SimpleNamespace(skelId=value) for value in (1, 0xAA644C88, 0xAA644C88, None, 2)]
        self.assertEqual(self.names['_mainAnimSkeletonId'](clips), 0xAA644C88)
        self.assertIsNone(self.names['_mainAnimSkeletonId']([]))


class ListControl:
    def __init__(self):
        self.items, self.index = [], -1

    def addString(self, text):
        self.items.append(text)

    def removeString(self, text):
        if text in self.items:
            self.items.remove(text)

    def resetContent(self):
        self.items, self.index = [], -1

    def selectString(self, text):
        self.index = self.items.index(text) if text in self.items else self.index

    def getSelectionIndex(self):
        return self.index

    def getStringForIndex(self, index):
        return self.items[index]

    def setText(self, text):
        self.text = text


class DialogTests(SelectionFixture):
    """Runs the real dialog class against stand-ins for the Win32 controls."""

    def open_dialog(self, name='ellie-costume-01-torso.pak', skeleton_id=0x1AE94937, clips=None):
        folder = Path(self.roots['TLOUP1']) / 'actor97'
        for filename in (name, 'anim-inspect.pak'):
            (folder / filename).write_bytes(b'')
        main = str(folder / name)
        self.options = types.SimpleNamespace(width=600, height=850, currentDir='', baseSkeleton='stale', dialog=None)
        self.names.update(
            dialogOptions=self.options, gameName='TLOUP1',
            DoubleClickTimer=namedtuple('DoubleClickTimer', 'name idx timer'), findRootDir=os.path.dirname,
            _readPakAnimations=lambda pak: clips or [],
            rapi=types.SimpleNamespace(getInputName=lambda: main, getLocalFileName=os.path.basename,
                                       getDirForFilePath=lambda path: os.path.dirname(path) + os.sep))
        exec(plugin_nodes('openOptionsDialogWindow'), self.names)
        pak = types.SimpleNamespace(path=main, modelSkelId=skeleton_id, jointOffset=None,
                                    geoOffset=None if clips else (0, 0))
        dialog = self.names['openOptionsDialogWindow'](600, 850, {'pak': pak})
        for control in ('pakList', 'loadList', 'baseList', 'gameBox', 'localBox', 'currentDirEditBox'):
            setattr(dialog, control, ListControl())
        dialog.localBox.items, dialog.gameBox.items = ['Local Folder', 'Base Directory'], list(self.games)
        dialog.loadList.addString(name)
        with contextlib.redirect_stdout(io.StringIO()) as self.log:
            dialog.setPakList()
            dialog.setBaseList(dialog.baseList)
        return dialog

    def double_click(self, dialog, name):
        dialog.pakList.selectString(name)
        dialog.selectPakListItem(None, 0, 0, 0)
        dialog.selectPakListItem(None, 0, 0, 0)
        dialog.clicker = dialog.clicker._replace(timer=0)

    def test_files_added_after_changing_folder_keep_a_valid_path(self):
        dialog = self.open_dialog()
        self.double_click(dialog, '..')
        self.double_click(dialog, 'actor97')
        self.double_click(dialog, 'anim-inspect.pak')
        self.assertEqual(len(dialog.fullLoadItems), 2)
        for path in dialog.fullLoadItems:
            self.assertTrue(os.path.isfile(path), path)

    def test_files_added_from_the_starting_folder_still_work(self):
        dialog = self.open_dialog()
        self.double_click(dialog, 'anim-inspect.pak')
        self.assertTrue(all(os.path.isfile(path) for path in dialog.fullLoadItems))

    def test_model_reference_selects_the_base_skeleton(self):
        dialog = self.open_dialog('ellie-farm-body.pak', 0xAA644C88)
        self.assertEqual(self.options.baseSkeleton, os.path.join('actor97', 'ellie-skel.pak'))
        self.assertEqual(dialog.baseList.getStringForIndex(dialog.baseIdx), self.options.baseSkeleton)

    def test_animation_paks_select_the_skeleton_of_their_clips(self):
        self.open_dialog('anim-ellie.pak', None, [types.SimpleNamespace(skelId=0xAA644C88)])
        self.assertEqual(self.options.baseSkeleton, os.path.join('actor97', 'ellie-skel.pak'))

    def test_unknown_reference_leaves_the_choice_to_the_user(self):
        dialog = self.open_dialog(skeleton_id=0x12345678)
        self.assertIsNone(self.options.baseSkeleton)
        self.assertEqual(dialog.baseIdx, -1)
        self.assertIn('12345678', self.log.getvalue())

    def test_models_without_a_reference_fall_back_to_the_filename(self):
        self.open_dialog(skeleton_id=None)
        self.assertEqual(self.options.baseSkeleton, os.path.join('actor97', 't1x-ellie-skel.pak'))

    def test_switching_game_rebuilds_the_skeleton_list(self):
        dialog = self.open_dialog('ellie-farm-body.pak', 0xAA644C88)
        dialog.gameBox.index = self.games.index('TLOU2')
        dialog.selectGameBoxItem(None, 0, 0, 0)
        exact = self.path('TLOUP1', 'ellie-skel.pak')
        self.assertEqual(dialog.baseList.items, [os.path.join('actor97', 'abby-skel.pak'), exact])
        self.assertEqual(self.options.baseSkeleton, exact)


class LayoutTests(unittest.TestCase):
    def test_a_skeleton_from_another_game_does_not_change_the_pak_layout(self):
        source = PLUGIN / 'fmt_nd_pak.py'
        package = next(node for node in ast.parse(source.read_text(encoding='utf-8')).body
                       if isinstance(node, ast.ClassDef) and node.name == 'PakFile')
        method = next(node for node in package.body if getattr(node, 'name', None) == 'loadBaseSkeleton')
        options = types.SimpleNamespace(isTLOUP1=False, isTLOU2=True)
        names = {'dialogOptions': options, 'ResItemPaddingSz': 32, 'NoeBitStream': lambda data: data,
                 'rapi': types.SimpleNamespace(checkFileExists=lambda path: True, loadIntoByteArray=lambda path: b'')}

        class SkeletonPak:
            boneList, boneMap, broken = ['root'], [0], False

            def __init__(self, stream, options):
                pass

            def readPak(self):
                options.isTLOUP1, options.isTLOU2, names['ResItemPaddingSz'] = True, False, 48
                if SkeletonPak.broken:
                    raise ValueError('bad skeleton')

        names['PakFile'] = SkeletonPak
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), 'exec'), names)
        model = types.SimpleNamespace()
        self.assertEqual(names['loadBaseSkeleton'](model, 'skel.pak'), 1)
        self.assertEqual(model.boneList, ['root'])
        self.assertEqual((options.isTLOUP1, options.isTLOU2, names['ResItemPaddingSz']), (False, True, 32))
        SkeletonPak.broken = True
        with self.assertRaises(ValueError):
            names['loadBaseSkeleton'](model, 'skel.pak')
        self.assertEqual((options.isTLOUP1, options.isTLOU2, names['ResItemPaddingSz']), (False, True, 32))


if __name__ == '__main__':
    unittest.main(verbosity=2)
