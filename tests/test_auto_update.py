import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT=pathlib.Path(__file__).resolve().parents[1]/"scripts/auto-update.sh"
OLD="a"*40
NEW="b"*40
GIT=r"""#!/bin/bash
echo "git $*" >> "$MOCK_LOG"
case "$1" in
 branch) echo main;;
 status) if [[ "${DIRTY:-0}" == 1 ]]; then echo " M app.py"; fi;;
 remote) echo "${ORIGIN:-https://github.com/Motrish/Guildwatch.git}";;
 rev-parse) if [[ "$2" == HEAD ]]; then cat "$MOCK_HEAD"; else echo "$CANDIDATE"; fi;;
 fetch|merge-base) ;;
 -c) echo "$CANDIDATE" > "$MOCK_HEAD";;
 reset) echo "$OLD_SHA" > "$MOCK_HEAD";;
 *) exit 99;;
esac
exit 0
"""
DOCKER=r"""#!/bin/bash
echo "docker $*" >> "$MOCK_LOG"
if [[ "$1" == context && "$2" == show ]]; then
  echo "${MOCK_CONTEXT:-default}"
elif [[ "$1" == inspect ]]; then
  if [[ "$3" == '{{.Image}}' ]]; then echo "sha256:$4"; else echo "project-$4:latest"; fi
elif [[ "$1" == image ]]; then exit 0
elif [[ "$1" == compose ]]; then
  shift 3
  case "$1" in
    ps) if [[ "${@: -1}" == guildwatch || "${@: -1}" == worker || "${BOT:-0}" == 1 ]]; then echo "${@: -1}"; fi;;
    exec) if [[ "$*" == *pg_dump* ]]; then
      if [[ "${BACKUP_FAIL:-0}" == 1 ]]; then exit 1; fi
      printf 'PGDMP fixture'
    elif [[ "$*" == *pg_restore* ]]; then
      cat >/dev/null
      if [[ "${RESTORE_FAIL:-0}" == 1 ]]; then exit 1; fi
    fi;;
    build) if [[ "${BUILD_FAIL:-0}" == 1 ]]; then exit 1; fi;;
    up) ;;
    *) exit 98;;
  esac
else exit 97
fi
exit 0
"""
PYTHON=r"""#!/bin/bash
cat >/dev/null
echo "ci $*" >> "$MOCK_LOG"
[[ "${CI_OK:-0}" == 1 ]]
"""
CURL=r"""#!/bin/bash
[[ "${SIGNATURE_MISSING:-0}" == 0 ]] || exit 22
if [[ "${SIGNATURE_BAD:-0}" == 1 ]]; then printf invalid > "${@: -1}"; else cp "$TEST_SIGNATURE" "${@: -1}"; fi
"""
class HostUpdaterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keydir=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.keydir.cleanup)
        d=pathlib.Path(cls.keydir.name)
        cls.pub=d/"public.pem";cls.signature=d/"signature"
        private=d/"private.pem";manifest=d/"manifest"
        subprocess.run(["openssl","genpkey","-algorithm","RSA","-pkeyopt","rsa_keygen_bits:2048","-out",str(private)],check=True,capture_output=True)
        subprocess.run(["openssl","pkey","-in",str(private),"-pubout","-out",str(cls.pub)],check=True,capture_output=True)
        manifest.write_bytes(("Guildwatch_Server\n"+NEW+"\n").encode())
        subprocess.run(["openssl","dgst","-sha256","-sign",str(private),"-out",str(cls.signature),str(manifest)],check=True)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name)
        self.bin=self.root/"bin"; self.bin.mkdir()
        self.log=self.root/"log";self.log.touch()
        self.head=self.root/"head";self.head.write_text(OLD+"\n")
        for name,body in (("git",GIT),("docker",DOCKER),("python3",PYTHON),("curl",CURL)):
            p=self.bin/name;p.write_text(body);p.chmod(0o755)
        self.state=self.root/"state";self.state.mkdir(mode=0o700)
        (self.state/"update-public.pem").write_bytes(self.pub.read_bytes())
        self.env=dict(os.environ,PATH=str(self.bin)+":"+os.environ["PATH"],GUILDSYNC_UPDATE_STATE_DIR=str(self.state),MOCK_LOG=str(self.log),MOCK_HEAD=str(self.head),CANDIDATE=NEW,OLD_SHA=OLD,CI_OK="1",TEST_SIGNATURE=str(self.signature))
    def run_update(self,**flags):
        return subprocess.run(["bash",str(SCRIPT)],env=dict(self.env,**flags),text=True,capture_output=True,timeout=15)
    def test_legacy_origin(self):
        r=self.run_update(ORIGIN="https://github.com/Motrish/Guildsync_Server.git")
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(self.head.read_text().strip(),NEW)
    def test_unknown_origin_refused(self):
        r=self.run_update(ORIGIN="https://github.com/example/untrusted.git")
        self.assertNotEqual(r.returncode,0)
        self.assertNotIn("docker ",self.log.read_text())
    def test_skip_untested(self):
        r=self.run_update(CI_OK="0")
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertNotIn("docker ",self.log.read_text())
        self.assertEqual(self.head.read_text().strip(),OLD)
    def test_success_and_backup(self):
        r=self.run_update(BOT="1")
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(self.head.read_text().strip(),NEW)
        self.assertEqual(len(list((self.state/"backups").glob("guildwatch-*.dump"))),1)
        self.assertIn("build guildwatch worker discord-bot",self.log.read_text())
    def test_failed_build_restores_checkout(self):
        r=self.run_update(BUILD_FAIL="1")
        self.assertNotEqual(r.returncode,0)
        self.assertEqual(self.head.read_text().strip(),OLD)
        self.assertEqual((self.state/"failed").read_text().strip(),NEW)
        self.assertIn("up -d --no-build --no-deps --force-recreate guildwatch worker",self.log.read_text())
        self.log.write_text("")
        r=self.run_update()
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertNotIn("docker ",self.log.read_text())
    def test_backup_failure_prevents_update(self):
        r=self.run_update(BACKUP_FAIL="1")
        self.assertNotEqual(r.returncode,0)
        self.assertEqual(self.head.read_text().strip(),OLD)
        self.assertNotIn(" build ",self.log.read_text())

    def test_unreadable_dump_prevents_update(self):
        result = self.run_update(RESTORE_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.head.read_text().strip(), OLD)
        self.assertFalse(list((self.state / "backups").iterdir()))
        self.assertNotIn(" build ", self.log.read_text())

    def test_missing_signature(self):
        r=self.run_update(SIGNATURE_MISSING="1")
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(self.head.read_text().strip(),OLD)
        self.assertNotIn("docker ",self.log.read_text())
    def test_bad_signature(self):
        r=self.run_update(SIGNATURE_BAD="1")
        self.assertNotEqual(r.returncode,0)
        self.assertEqual(self.head.read_text().strip(),OLD)
        self.assertNotIn("docker ",self.log.read_text())
    def test_missing_trust_key(self):
        (self.state/"update-public.pem").unlink()
        r=self.run_update()
        self.assertNotEqual(r.returncode,0)
        self.assertEqual(self.head.read_text().strip(),OLD)


    def test_updater_refuses_symlink_lock_before_truncating_target(self):
        target=self.root/"unrelated"
        target.write_text("preserve")
        (self.state/"lock").symlink_to(target)
        result=self.run_update()
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(target.read_text(),"preserve")
        self.assertNotIn("docker ",self.log.read_text())


    def test_nonlocal_docker_context_prevents_update(self):
        r=self.run_update(MOCK_CONTEXT="remote")
        self.assertNotEqual(r.returncode,0)
        self.assertEqual(self.head.read_text().strip(),OLD)
        self.assertNotIn("docker compose",self.log.read_text())
