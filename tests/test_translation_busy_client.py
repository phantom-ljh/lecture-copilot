import shutil
import subprocess
from pathlib import Path

import pytest


def test_busy_clients_preserve_source_and_do_not_retry_automatically():
    if not shutil.which('node'):
        pytest.skip('Node is required for translation client checks')
    script = r'''
const assert = require('node:assert/strict');
global.window = {}; global.location = {href:'http://localhost/',origin:'http://localhost'};
require('./src/lecture_copilot/web/translation-client.js');
const classroom = require('./src/lecture_copilot/web/classroom-translation-client.js');
let calls = 0;
global.fetch = async () => { calls++; return {ok:false,status:429}; };
(async () => {
 const signal = new AbortController().signal;
 await assert.rejects(window.LectureTranslationClient.request(
   {translate_url:'/translate',translation_timeout_seconds:60},'original source',signal), /繁忙.*原文保留/);
 const queue = new classroom.Queue({captures_url:'/captures'}, {capture_id:'fixture'}, 'en', () => {});
 await assert.rejects(queue.fetch('/translations',{},new AbortController()), /繁忙.*原文与录音已保留/);
 assert.equal(calls,2);
})().catch(e => { console.error(e); process.exitCode=1; });
'''
    result = subprocess.run(['node','-e',script],cwd=Path(__file__).resolve().parents[1],
                            capture_output=True,text=True,check=False,timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
