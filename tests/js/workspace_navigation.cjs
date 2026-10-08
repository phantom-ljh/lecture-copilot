'use strict';
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const names=['classroom','materials','recordings','settings'];
const views=names.map(workspaceView=>({dataset:{workspaceView},hidden:false,retained:{recording:true}}));
const buttons=[...names,'all'].map(workspaceTarget=>({dataset:{workspaceTarget},attrs:{},
  setAttribute(k,v){this.attrs[k]=v;},addEventListener(type,fn){assert.equal(type,'click');this.click=fn;}}));
const history={open:false},description={textContent:''};
const document={querySelectorAll(s){return s==='[data-workspace-view]'?views:s==='[data-workspace-target]'?buttons:[history];},
  getElementById(id){assert.equal(id,'workspace-view-description');return description;}};
vm.runInNewContext(fs.readFileSync('src/lecture_copilot/web/workspace-navigation.js','utf8'),{document});
assert.deepEqual(views.map(v=>v.hidden),[false,true,true,true]);assert.equal(history.open,false);
const identity=views[0].retained;
buttons[1].click();assert.deepEqual(views.map(v=>v.hidden),[true,false,true,true]);
assert.equal(buttons[1].attrs['aria-pressed'],'true');assert.equal(buttons[0].attrs['aria-pressed'],'false');
buttons[0].click();assert.equal(views[0].retained,identity);assert.equal(identity.recording,true);
buttons[4].click();assert.equal(views.some(v=>v.hidden),false);assert.equal(history.open,true);
console.log('workspace navigation checks passed');
