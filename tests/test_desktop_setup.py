"""Exercise first-run decisions without ever writing OS startup settings."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_first_run_consent_progress_and_recovery():
    script = """
import assert from 'node:assert/strict';
import {createSetup} from './ui/setup.js';
import {coverage, savedCopies} from './ui/coverage.js';

function fixture(platform, denied = false) {
  const nodes = new Map();
  function get(id) {
    if (!nodes.has(id)) nodes.set(id, {checked: id === "setup-login", focus(){}, removeAttribute(){}});
    return nodes.get(id);
  }
  globalThis.document = {getElementById:get};
  const calls = [];
  const invoke = async (name, args) => {
    calls.push([name,args]);
    if (name === 'launch_at_login') {
      if (denied && args.enabled) throw Error('denied');
      return !!args.enabled;
    }
  };
  const setup = createSetup(invoke, {choose(){},retry(){}},()=>{});
  setup.start(platform);
  return {setup, get, calls};
}
const folder = {name:'Reports', covered:47, pending:0, unavailable:0};
const {setup,get,calls} = fixture('windows');
assert(!get('setup-folder').hidden);
setup.update({...folder,scanning:true,progress:[8,47]},false);
assert.equal(get('setup-progress').value,8);
assert(get('dismiss-welcome').hidden);
setup.update(folder,false);
assert.equal(get('setup-coverage').textContent,'Watching 47 spreadsheets');
assert.equal(calls.length,0);
await get('dismiss-welcome').onclick();
assert.deepEqual(calls.map(([cmd,args])=>args.action ?? cmd),
  ['launch_at_login','launch_at_login','set_preferences','finish-setup']);
assert.equal(calls[1][1].enabled,true);
assert.equal(setup.active,false);
const skip=fixture('windows');
skip.get('setup-skip').onclick();
skip.get('setup-login').checked=false;
await skip.get('dismiss-welcome').onclick();
assert(!skip.calls.some(([cmd,args])=>args.enabled));
const denied=fixture('macos',true);
assert(denied.get('setup-folder').hidden);
await denied.get('dismiss-welcome').onclick();
assert(denied.setup.active && denied.get('setup-error').textContent);
await denied.get('dismiss-welcome').onclick();
assert(!denied.setup.active);
assert.equal(denied.calls.filter(([,args])=>args.enabled).length,1);
const linux=fixture('linux');
await linux.get('dismiss-welcome').onclick();
assert(!linux.calls.some(([cmd])=>cmd==='launch_at_login'));
assert(coverage({...folder,offline:true}).limited);
assert(!coverage({...folder,offline:true}).text.includes("47"));
assert(coverage({...folder,unavailable:2}).text.includes("2 files unavailable"));
assert(coverage({...folder,index_unavailable:true}).text.includes("Settings"));
assert.equal(coverage(folder).label,"Watching");
assert.equal(coverage({...folder,covered:1,pending:1}).text,"Watching 1 spreadsheet · 1 new file to review");
assert.equal(coverage({...folder,pending:2}).text,"Watching 47 spreadsheets · 2 new files to review");
assert.equal(coverage({...folder,scanning:true,progress:[12,47]}).text,"Getting started · 12 of 47 spreadsheets");
assert.equal(savedCopies(47,12400000),"47 saved copies · 12.4 MB");
assert.equal(savedCopies(1,5000),"1 saved copy · <0.1 MB");
assert.equal(coverage(folder,true).label,'Paused');
assert.equal(coverage({...folder,needs:2}).label,'Needs a look');
"""
    subprocess.run(["node", "--input-type=module", "-e", script],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_change_folder_cancellation_failure_and_success():
    script = """
import assert from 'node:assert/strict';
import {createFolder} from './ui/folder.js';
const events = {}, nodes = new Map();
function get(id) {
  if (!nodes.has(id)) nodes.set(id, {
    hidden: id !== "preferences", attachShadow(){return {};}, classList:{toggle(){}},
    removeAttribute(){}, replaceChildren(){}
  });
  return nodes.get(id);
}
globalThis.document = {getElementById:get};
const actions=[];
let mode="cancel";
const invoke=async (cmd, args) => {
  assert.equal(cmd,"folder_action");
  actions.push(args);
  if (args.action==="change") {
    assert(get("stop-folder").disabled && get("change-folder").disabled);
    if (mode==="fail") throw "Can’t read folder";
    if (mode==="switch") {
      events["folder-switch-progress"]({payload:[1,3]});
      assert.match(get("switch-progress").textContent,/1 of 3/);
    }
  }
  const switched = mode==="switch";
  const name = switched ? "New folder" : "Original";
  return {name,switched,coverage:{name,covered:3},count:3,bytes:300000,
    supported:true,notice:"",rows:[],choices:[]};
};
const ui = createFolder(invoke,async (name,cb)=>{events[name]=cb},()=>{},()=>{});
await ui.start();
const change=get("change-folder");
assert(!change.hidden);
const original=get("folder-storage").textContent;
await change.onclick();
assert.equal(get("folder-storage").textContent,original);
mode="fail";
await change.onclick();
assert.equal(get("folder-error").textContent,"Can’t read folder");
assert.equal(get("folder-storage").textContent,original);
mode="switch";
await change.onclick();
assert.match(get("folder-storage").textContent,/New folder/);
assert(!change.disabled && !get("stop-folder").disabled && get("switch-progress").hidden);
assert.deepEqual(actions.map(x=>x.action),["status","change","change","change"]);
assert(actions.every(x=>Object.keys(x).length===1));
"""
    subprocess.run(["node", "--input-type=module", "-e", script],
                   cwd=Path(__file__).resolve().parents[1] / "desktop", check=True)
