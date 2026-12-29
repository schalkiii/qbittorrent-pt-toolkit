import hashlib
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
MOD_PATH = REPO_ROOT / "qbtools" / "qbittorrent-migrate-restore.py"
sys.path.insert(0, str(REPO_ROOT / "qbtools"))

spec = importlib.util.spec_from_file_location("qb_migrate_restore", MOD_PATH)
mr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mr)


def _make_torrent(name: str, files=None, length=None, announce="https://t.example/announce", source=b"SiteA") -> bytes:
    info = {b"name": name.encode("utf-8"), b"piece length": 16384, b"pieces": b"0" * 20, b"source": source}
    if files is not None:
        info[b"files"] = [{b"path": [p.encode("utf-8") for p in rel.split("/")], b"length": sz} for rel, sz in files]
    else:
        info[b"length"] = length
    return mr.bencode({b"announce": announce.encode("ascii"), b"info": info})


class BencodeAndLayoutTests(unittest.TestCase):
    def test_bencode_roundtrip_and_infohash(self):
        raw = _make_torrent("RootDir", files=[("a.mkv", 100), ("sub/b.nfo", 20)])
        ih, info = mr.torrent_info_hash_and_info(raw)
        self.assertEqual(ih, hashlib.sha1(mr.bencode(info)).hexdigest())
        # announce 不同但 info 相同 => infohash 相同
        raw2 = _make_torrent("RootDir", files=[("a.mkv", 100), ("sub/b.nfo", 20)], announce="https://other.example/ann")
        self.assertEqual(mr.torrent_info_hash_and_info(raw2)[0], ih)

    def test_torrent_qb_file_map_utf8_and_pad(self):
        info = {
            b"name": b"OldName",
            b"name.utf-8": "中文目录".encode("utf-8"),
            b"files": [
                {b"path": [b"movie.mkv"], b"length": 500},
                {b"path": [b"pad"], b"length": 0, b"attr": b"p"},
                {b"path": [b".pad", b"1024"], b"length": 1024},
            ],
        }
        fmap = mr.torrent_qb_file_map(info)
        self.assertEqual(fmap, {"中文目录/movie.mkv": 500})

    def test_single_file_map(self):
        raw = _make_torrent("Movie.mkv", length=12345)
        _, info = mr.torrent_info_hash_and_info(raw)
        self.assertEqual(mr.torrent_qb_file_map(info), {"Movie.mkv": 12345})

    def test_safe_path_rejects_traversal(self):
        base = "J:\\Download"
        self.assertIsNone(mr._safe_full_path(base, "../evil.mkv"))
        self.assertIsNone(mr._safe_full_path(base, "a/../../evil.mkv"))
        self.assertIsNone(mr._safe_full_path(base, "C:/evil.mkv"))
        ok = mr._safe_full_path(base, "sub/a.mkv")
        self.assertIsNotNone(ok)
        self.assertTrue(ok.lower().startswith("j:\\download"))


class DiskVerifyTests(unittest.TestCase):
    def test_verify_files_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "Root" / "a.bin"
            p.parent.mkdir(parents=True)
            p.write_bytes(b"x" * 100)
            cache = {}
            ok, _ = mr.verify_files_on_disk(tmp, {"Root/a.bin": 100}, cache)
            self.assertTrue(ok)
            self.assertEqual(len(cache), 1)
            ok2, problems = mr.verify_files_on_disk(tmp, {"Root/a.bin": 99, "Root/missing.mkv": 1}, cache)
            self.assertFalse(ok2)
            self.assertEqual(len(problems), 2)


class AddReplyTests(unittest.TestCase):
    def _resp(self, code, text):
        r = mock.Mock()
        r.status_code = code
        r.text = text
        return r

    def test_parse_add_reply_variants(self):
        self.assertTrue(mr.parse_add_reply(self._resp(200, "Ok."))[0])
        self.assertTrue(mr.parse_add_reply(self._resp(202, '{"success_count":0,"pending_count":1,"failure_count":0}'))[0])
        self.assertFalse(mr.parse_add_reply(self._resp(200, '{"success_count":0,"pending_count":0,"failure_count":1}'))[0])
        self.assertFalse(mr.parse_add_reply(self._resp(409, ""))[0])


class SiblingMatchTests(unittest.TestCase):
    def test_match_exact_layout_protection_and_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_path = tmp
            (Path(save_path) / "Root").mkdir()
            (Path(save_path) / "Root" / "movie.mkv").write_bytes(b"a" * 1000)
            (Path(save_path) / "Root" / "extra.nfo").write_bytes(b"n" * 10)
            anchor_map = {"Root/movie.mkv": 1000, "Root/extra.nfo": 10}

            # 1. 合法跨站辅种（info.source 不同 => infohash 不同，但布局完全一致）
            good_raw = _make_torrent("Root", files=[("movie.mkv", 1000), ("extra.nfo", 10)], source=b"SiteB")
            ih_good = mr.torrent_info_hash_and_info(good_raw)[0]
            # 2. 内层文件一样但根目录名不同 => inner 签名预筛通过，但全路径映射不符
            bad_layout_raw = _make_torrent("RootRenamed", files=[("movie.mkv", 1000), ("extra.nfo", 10)], source=b"SiteC")
            ih_bad = mr.torrent_info_hash_and_info(bad_layout_raw)[0]
            # 3. 布局一样但在保护名单里
            prot_raw = _make_torrent("Root", files=[("movie.mkv", 1000), ("extra.nfo", 10)], source=b"SiteD")
            ih_prot = mr.torrent_info_hash_and_info(prot_raw)[0]

            raw_by_hash = {ih_good: good_raw, ih_bad: bad_layout_raw, ih_prot: prot_raw}
            j_meta = [
                {"hash": ih_good, "name": "good", "tags": ["馒头"], "files": [["movie.mkv", 1000], ["extra.nfo", 10]]},
                {"hash": ih_bad, "name": "bad", "tags": [], "files": [["movie.mkv", 1000], ["extra.nfo", 10]]},
                {"hash": ih_prot, "name": "prot", "tags": [], "files": [["movie.mkv", 1000], ["extra.nfo", 10]]},
            ]
            sig_index = mr.build_j_signature_index(j_meta)
            matched, stats = mr.match_anchor_siblings(
                "anchorhash", anchor_map, save_path, sig_index, {ih_prot},
                lambda h: raw_by_hash[h], {},
            )
            self.assertEqual([m["hash"] for m in matched], [ih_good])
            self.assertEqual(matched[0]["tags"], "馒头")
            self.assertEqual(stats["layout_mismatch"], 1)
            self.assertEqual(stats["protected_skip"], 1)  # 仅 ih_prot 命中 candidates 且被保护名单拦下

    def test_disk_mismatch_skipped(self):
        # 模拟 anchor_map 里记录了磁盘上不存在的尺寸，且候选布局与其相等 -> 触发 disk_mismatch
        with tempfile.TemporaryDirectory() as tmp:
            anchor_map = {"ghost.bin": 999}
            raw = _make_torrent("ghost.bin", length=999, source=b"Other")
            ih = mr.torrent_info_hash_and_info(raw)[0]
            j_meta = [{"hash": ih, "name": "ghost.bin", "files": [["ghost.bin", 999]]}]
            sig_index = mr.build_j_signature_index(j_meta)
            matched, stats = mr.match_anchor_siblings("anchor", anchor_map, tmp, sig_index, set(), lambda h: raw, {})
            self.assertEqual(matched, [])
            self.assertEqual(stats["disk_mismatch"], 1)


class MigrateRollbackTests(unittest.TestCase):
    def test_failure_rolls_back_source_resume(self):
        t_item = {"hash": "A" * 40, "save_path": "J:\\Download", "progress": 1.0, "tags": "测试", "state": "stalledUP"}
        h = t_item["hash"].lower()
        with mock.patch.object(mr, "query_states") as mq, \
                mock.patch.object(mr, "export_torrent_bytes", return_value=b"d4:infod4:name1:xe"), \
                mock.patch.object(mr, "source_pause") as mp, \
                mock.patch.object(mr, "source_resume") as mres, \
                mock.patch.object(mr, "add_seed_mode_torrent", return_value=(True, "ok")), \
                mock.patch.object(mr, "verify_target_seeding", return_value={h: (False, "超时未进入做种态")}):
            # 源端首次 fresh 查询返回完成；暂停后轮询返回 pausedUP
            mq.side_effect = [
                {h: dict(t_item)},   # src_fresh
                {},                  # target_cur
                {h: {**t_item, "state": "pausedUP"}},  # 暂停后检查
            ]
            res = mr.migrate_one_batch(
                [t_item], mock.Mock(), mock.Mock(), None, set(), "", False, 10
            )
            self.assertIn(h, res["failed"])
            self.assertEqual(mres.call_args[0][1], [h])
            mp.assert_called()


class TrackerExcludeTests(unittest.TestCase):
    def test_announce_urls_and_tracker_excluded(self):
        info = {b"name": b"x", b"piece length": 16384, b"pieces": b"0" * 20, b"length": 1}
        doc = {b"announce": b"https://star-space.net/announce.php?passkey=abc",
               b"announce-list": [[b"https://star-space.net/announce.php"], [b"https://other.example/ann"]],
               b"info": info}
        urls = mr.torrent_announce_urls(mr.bencode(doc))
        self.assertEqual(len(urls), 3)
        self.assertTrue(mr.tracker_excluded(urls, ["STAR-SPACE"]))
        self.assertFalse(mr.tracker_excluded(urls, ["xingwan"]))

    def test_split_source_by_progress_keeps_star_space(self):
        items = [
            {"hash": "1", "progress": 1.0, "state": "stalledUP", "tracker": "https://star-space.net/a"},
            {"hash": "2", "progress": 1.0, "state": "stalledUP", "tracker": "https://cc.mypt.cc/a"},
            {"hash": "3", "progress": 0.5, "state": "downloading", "tracker": "https://cc.mypt.cc/a"},
            {"hash": "4", "progress": 0.0, "state": "missingFiles", "tracker": ""},
        ]
        ready, inc, keep = mr.split_source_by_progress(items, ["star-space"])
        self.assertEqual([t["hash"] for t in ready], ["2"])
        self.assertEqual({t["hash"] for t in inc}, {"3", "4"})
        self.assertEqual([t["hash"] for t in keep], ["1"])

    def test_cross_seed_skips_excluded_tracker(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Root").mkdir()
            (Path(tmp) / "Root" / "movie.mkv").write_bytes(b"a" * 1000)
            amap = {"Root/movie.mkv": 1000}
            raw_ss = _make_torrent("Root", files=[("movie.mkv", 1000)], announce="https://star-space.net/announce", source=b"SS")
            ih_ss = mr.torrent_info_hash_and_info(raw_ss)[0]
            j_meta = [{"hash": ih_ss, "name": "ss", "tracker_hosts": ["star-space.net"], "files": [["movie.mkv", 1000]]}]
            sig_index = mr.build_j_signature_index(j_meta)
            matched, stats = mr.match_anchor_siblings(
                "anchor", amap, tmp, sig_index, set(), lambda h: raw_ss, {}, exclude_trackers=["star-space"]
            )
            self.assertEqual(matched, [])
            self.assertEqual(stats["tracker_excluded"], 1)


class OrganizeJTests(unittest.TestCase):
    def test_classify_category_rules(self):
        self.assertEqual(mr.classify_category_key("J:\\Godforbid", "Movie.2024.1080p.mkv", []), "godforbid")
        self.assertEqual(mr.classify_category_key("J:\\Games", "SomeGame", [("game.exe", 10)]), "games")
        tv_files = [(f"ep{i}.mkv", 100) for i in range(6)]
        self.assertEqual(mr.classify_category_key("J:\\Download", "Show", tv_files), "tv")
        anime_name = "[LoliHouse] Show - 01 [1080p]"
        self.assertEqual(mr.classify_category_key("J:\\Download", anime_name, [("ep01.mkv", 100)]), "anime")
        # 蓝光原盘：BDMV/STREAM 下的 m2ts 不算剧集文件数；非剧集名归 movies
        bd_files = [("BDMV/STREAM/00001.m2ts", 10**9), ("BDMV/STREAM/00002.m2ts", 10**9)]
        self.assertEqual(mr.classify_category_key("J:\\Download", "BLADES_HKG_BD-CMCT", bd_files), "movies")
        self.assertEqual(mr.classify_category_key("J:\\Download", "SomeShow.S01.BluRay", bd_files), "tv")
        self.assertEqual(mr.classify_category_key("J:\\Download", "PlainMovie.2024.1080p.BluRay", [("a.mkv", 5)]), "movies")

    def test_planned_j_location(self):
        self.assertEqual(mr.planned_j_location("K:\\Download", "K:\\Download", "Game", [("a.exe", 1)]), "K:\\Download")
        self.assertEqual(mr.planned_j_location("J:\\Download", "J:\\Games", "Game", [("a.exe", 1)]), "J:\\Games")
        self.assertEqual(mr.planned_j_location("J:\\Download", "", "M.2024.1080p.BluRay", [("m.mkv", 1)]), "J:\\Movies")

    def _run_batch(self, mv_ok):
        h = "a" * 40
        raw = _make_torrent("Movie.2024.1080p.BluRay", files=[("m.mkv", 1000)])
        item = {"hash": h, "name": "Movie.2024.1080p.BluRay", "save_path": "J:\\Download", "tags": ""}
        src_state = {h: {"hash": h, "save_path": "J:\\Movies", "progress": 1.0, "state": "pausedUP", "upspeed": 0}}
        s_client, t_client = mock.Mock(), mock.Mock()
        t_client.post.return_value = mock.Mock(status_code=200, text="Ok.", content=b"Ok.")
        with mock.patch.object(mr, "query_states", side_effect=lambda cli, hs, **kw: dict(src_state) if cli is s_client else {}), \
                mock.patch.object(mr, "export_torrent_bytes", return_value=raw), \
                mock.patch.object(mr, "source_pause") as sp_pause, \
                mock.patch.object(mr, "source_resume") as sp_resume, \
                mock.patch.object(mr, "set_location_and_wait", return_value=(mv_ok, "J:\\Movies" if mv_ok else "超时")) as slw, \
                mock.patch.object(mr, "add_seed_mode_torrent", return_value=(True, "Ok.")) as add_t, \
                mock.patch.object(mr, "verify_target_seeding", return_value={h: (True, "uploading")}):
            res = mr.migrate_one_batch([item], s_client, t_client, None, set(), "", False, 10, organize_j=True)
        self.assertEqual(sp_pause.call_count, 1)
        return res, add_t, sp_resume, slw

    def test_organize_j_moves_then_adds_to_category_dir(self):
        res, add_t, sp_resume, slw = self._run_batch(True)
        h = "a" * 40
        self.assertIn(h, res["migrated"])
        self.assertEqual(res["failed"], {})
        self.assertEqual(add_t.call_args.args[2], "J:\\Movies")
        self.assertEqual(slw.call_args.args[2], "J:\\Movies")
        sp_resume.assert_not_called()

    def test_organize_j_move_failure_skips_add_and_resumes_source(self):
        res, add_t, sp_resume, slw = self._run_batch(False)
        h = "a" * 40
        self.assertIn(h, res["failed"])
        add_t.assert_not_called()
        self.assertTrue(sp_resume.called)
        self.assertEqual(slw.call_count, 1)


class QBAuthLegacyCookieTests(unittest.TestCase):
    def test_qb46_sid_cookie_accepted(self):
        import qb_auth
        fake_session = mock.Mock()
        fake_session.cookies.keys.return_value = ["SID"]
        fake_resp = mock.Mock(status_code=200, text="Ok.")
        fake_session.post.return_value = fake_resp
        with mock.patch.object(qb_auth.requests, "Session", return_value=fake_session):
            client = qb_auth.QBClient.build("http://127.0.0.1:9092", username="admin", password="test-pass")
            self.assertEqual(client.auth_mode, "password")

    def test_no_cookie_still_rejected(self):
        import qb_auth
        fake_session = mock.Mock()
        fake_session.cookies.keys.return_value = []
        fake_session.post.return_value = mock.Mock(status_code=200, text="Fails.")
        with mock.patch.object(qb_auth.requests, "Session", return_value=fake_session):
            with self.assertRaises(qb_auth.AuthError):
                qb_auth.QBClient.build("http://127.0.0.1:9092", username="admin", password="test-pass")


if __name__ == "__main__":
    unittest.main()
