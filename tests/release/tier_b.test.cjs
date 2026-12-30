const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const file = path.resolve(__dirname, '../../tools/release/tier_b.cjs');
test('Tier-B requires current-head claude[bot] approval and rejects self-approval', () => {
  assert.ok(fs.existsSync(file), 'Tier-B policy missing');
  const {verdict} = require(file);
  const pr = {user:{login:'alex'},head:{sha:'abc'},labels:[{name:'tier-b'}]};
  assert.equal(verdict(pr, [{id:1,user:{login:'alex'},state:'APPROVED',commit_id:'abc',body:'Reviewed head abc'}]).conclusion,'failure');
  assert.equal(verdict(pr, [{id:1,user:{login:'claude[bot]'},state:'APPROVED',commit_id:'abc',body:'Reviewed head abc'}]).conclusion,'success');
});
test('stale, dismissed and superseded approvals cannot pass', () => {
  assert.ok(fs.existsSync(file), 'Tier-B policy missing');
  const {verdict} = require(file);
  const pr = {user:{login:'alex'},head:{sha:'abc'},labels:[{name:'tier-b'}]};
  for (const state of ['DISMISSED','CHANGES_REQUESTED']) {
    assert.equal(verdict(pr,[{id:1,user:{login:'claude[bot]'},state:'APPROVED',commit_id:'abc',body:'Reviewed head abc'},
      {id:2,user:{login:'claude[bot]'},state,commit_id:'abc',body:'Reviewed head abc'}]).conclusion,'failure');
  }
  assert.equal(verdict(pr,[{id:1,user:{login:'claude[bot]'},state:'APPROVED',commit_id:'old',body:'Reviewed head old'}]).conclusion,'failure');
  assert.equal(verdict({...pr,labels:[]},[]).conclusion,'success');
});

test('a sweep groups an unlabeled PR with a failing Tier-B sibling on the same head', async () => {
  const {evaluate} = require(file);
  const prs = [
    {number:1,state:'open',user:{login:'alex'},head:{sha:'same'},labels:[{name:'tier-b'}]},
    {number:2,state:'open',user:{login:'alex'},head:{sha:'same'},labels:[]},
  ];
  const created=[];
  const github={rest:{pulls:{get:()=>{},list:()=>{},listReviews:()=>{},listFiles:()=>{}},checks:{listForRef:()=>{},create:async x=>created.push(x)}},
    paginate:async (fn,args)=>fn===github.rest.pulls.list ? prs : []};
  github.rest.pulls.get=async(args)=>({data:prs.find(pr=>pr.number===args.pull_number)});
  await evaluate(github,{repo:{owner:'alexander-bain',repo:'bainluck'},eventName:'schedule',payload:{}});
  assert.equal(created.length,1);
  assert.equal(created[0].conclusion,'failure');
});

test('refreshed Tier-B sibling joining a head cannot disappear from the group',async()=>{
  const {evaluate}=require(file);
  const old=[{number:1,state:'open',user:{login:'alex'},head:{sha:'old'},labels:[{name:'tier-b'}]},
    {number:2,state:'open',user:{login:'alex'},head:{sha:'same'},labels:[]}];
  const current=old.map(pr=>({...pr,head:{sha:'same'}}));const created=[];
  const github={rest:{pulls:{get:async args=>({data:current.find(p=>p.number===args.pull_number)}),list:()=>{},listReviews:()=>{},listFiles:()=>{}},checks:{listForRef:()=>{},create:async c=>created.push(c)}},
    paginate:async fn=>fn===github.rest.pulls.list?old:[]};
  await evaluate(github,{repo:{owner:'alexander-bain',repo:'bainluck'},eventName:'schedule',payload:{}});
  assert.equal(created.find(c=>c.head_sha==='same')?.conclusion,'failure');
});

test('the scheduled sweep reconciles a dismissed review on another head',async()=>{
  const {evaluate}=require(file);
  const prs=[{number:1,state:'open',user:{login:'alex'},head:{sha:'a'},labels:[{name:'tier-b'}]},
    {number:2,state:'open',user:{login:'alex'},head:{sha:'b'},labels:[]}];const created=[];
  const github={rest:{pulls:{get:async args=>({data:prs.find(p=>p.number===args.pull_number)}),list:()=>{},listReviews:()=>{},listFiles:()=>{}},checks:{listForRef:()=>{},create:async c=>created.push(c)}},
    paginate:async fn=>fn===github.rest.pulls.list?prs:[]};
  await evaluate(github,{repo:{owner:'alexander-bain',repo:'bainluck'},eventName:'schedule',payload:{}});
  assert.equal(created.find(c=>c.head_sha==='a')?.conclusion,'failure');
});

test('membership changes during the final check lookup force a fresh verdict',async()=>{
  const {evaluate}=require(file);
  let pr={number:1,state:'open',user:{login:'alex'},head:{sha:'same'},labels:[]};let changed=false;const created=[];
  const github={rest:{pulls:{get:async()=>({data:{...pr,labels:[...pr.labels]}}),list:()=>{},listReviews:()=>{},listFiles:()=>{}},checks:{listForRef:()=>{},create:async c=>created.push(c)}},
    paginate:async fn=>{
      if(fn===github.rest.pulls.list)return[{...pr,labels:[...pr.labels]}];
      if(fn===github.rest.checks.listForRef && !changed){changed=true;pr={...pr,labels:[{name:'tier-b'}]};}
      return[];
    }};
  await evaluate(github,{repo:{owner:'alexander-bain',repo:'bainluck'},payload:{pull_request:{number:1}}});
  assert.equal(created.at(-1)?.conclusion,'failure');
});


test('policy files use the same current-head Claude approval as ordinary files', async () => {
  const {evaluate}=require(file);
  for (const filename of ['.github/workflows/tier-b-review.yml',
    'docs/release-loop/tier-b-review-brief.md', 'tools/release/tier_b.cjs',
    '.github/workflows/tier-b.yml', 'backend/app/example.py']) {
    for (const login of ['claude[bot]', 'reviewer', 'github-actions[bot]']) {
      const pr={number:1,state:'open',user:{login:'alex'},head:{sha:'head'},labels:[{name:'tier-b'}]};
      const client=policyClient([pr]);
      client.github.rest.pulls.listReviews=async()=>[{id:1,user:{login},state:'APPROVED',commit_id:'head',body:'Reviewed head head'}];
      client.github.rest.pulls.listFiles=async()=>assert.fail(`file scope must not alter approval: ${filename}`);
      await evaluate(client.github,{repo,eventName:'pull_request_target',payload:{pull_request:{number:1}}});
      assert.equal(client.created[0].conclusion,login==='claude[bot]'?'success':'failure');
      assert.doesNotMatch(client.created[0].output.summary,/Alex must merge/);
    }
  }
});

test('a human approval or a different bot never substitutes for Claude',()=>{
  const {verdict}=require(file);
  const pr={user:{login:'author'},head:{sha:'head'},labels:[{name:'tier-b'}]};
  for(const login of ['fable','alexander-bain','reviewer','github-actions[bot]']) {
    assert.equal(verdict(pr,[{id:1,user:{login},state:'APPROVED',commit_id:'head',body:'Reviewed head head'}]).conclusion,'failure');
  }
  assert.equal(verdict({...pr,user:{login:'claude[bot]'}},
    [{id:1,user:{login:'claude[bot]'},state:'APPROVED',commit_id:'head',body:'Reviewed head head'}]).conclusion,'failure');
});

// Count actual mock API requests, including publishes, on the population that
// exhausted the installation budget. No network or extra dependencies needed.
function policyClient(prs) {
  const calls=[],created=[];
  const clone=pr=>({...pr,head:{...pr.head},labels:pr.labels.map(label=>({...label}))});
  const request=(method,args)=>calls.push({method,...args});
  const github={rest:{pulls:{},checks:{}},paginate:async(fn,args)=>fn(args)};
  github.rest.pulls.list=async args=>{request('list',args);return prs.map(clone);};
  github.rest.pulls.get=async args=>{request('get',args);return {data:clone(prs.find(pr=>pr.number===args.pull_number))};};
  github.rest.pulls.listReviews=async args=>{request('reviews',args);return [];};
  github.rest.pulls.listFiles=async args=>{request('files',args);return [];};
  github.rest.checks.listForRef=async args=>{request('checks',args);return [];};
  github.rest.checks.create=async args=>{request('create',args);created.push(args);};
  return {github,calls,created};
}
const repo={owner:'alexander-bain',repo:'bainluck'};

test('the retired alex-approved label has no approval effect or attribution lookups',async()=>{
  const {evaluate}=require(file);
  const pr={number:1,state:'open',user:{login:'alexander-bain'},head:{sha:'head'},
    labels:[{name:'tier-b'},{name:'alex-approved'}]};
  const client=policyClient([pr]);
  client.github.rest.issues={listEvents:async()=>assert.fail('label attribution was retired')};
  client.github.rest.repos={getCommit:async()=>assert.fail('label timestamp exit was retired')};
  await evaluate(client.github,{repo,eventName:'pull_request_target',payload:{pull_request:{number:1}}});
  assert.equal(client.created[0].conclusion,'failure');
  client.github.rest.pulls.listReviews=async()=>[
    {id:1,user:{login:'claude[bot]'},state:'APPROVED',commit_id:'head',body:'Reviewed head head'}];
  await evaluate(client.github,{repo,eventName:'pull_request_target',payload:{pull_request:{number:1}}});
  assert.equal(client.created.at(-1).conclusion,'success');
});

const openPRs=()=>Array.from({length:74},(_,i)=>({number:i+1,state:'open',user:{login:'author'},
  head:{sha:`head-${i+1}`},labels:i<6?[{name:'tier-b'}]:[]}));
const reviewerRun=(overrides={})=>({action:'completed',workflow_run:{
  name:'Tier-B review',path:'.github/workflows/tier-b-review.yml',event:'pull_request',
  status:'completed',head_sha:'head-1',pull_requests:[{number:1}],...overrides}});
const triggerRun=(overrides={})=>({action:'completed',workflow_run:{
  name:'Tier-B policy trigger',path:'.github/workflows/tier-b-trigger.yml',event:'pull_request',
  status:'completed',head_sha:'head-1',pull_requests:[{number:1}],...overrides}});

for (const [eventName,payload] of [
  ['pull_request_target',{pull_request:{number:1}}],
  ['workflow_run',reviewerRun()],
  ['workflow_run',triggerRun()],
  ['repository_dispatch',{client_payload:{pull_number:1}}],
  ['workflow_dispatch',{inputs:{pull_number:'1'}}],
]) test(`${eventName} ${payload.workflow_run?.name || payload.action || ''} evaluates only its PR, even with 74 open PRs`,async()=>{
  const {evaluate}=require(file);
  const {github,calls,created}=policyClient(openPRs());
  await evaluate(github,{repo,eventName,payload});
  assert.equal(calls.filter(c=>c.method==='list').length,0);
  assert.deepEqual(calls.filter(c=>c.pull_number).map(c=>c.pull_number),[1,1,1]);
  assert.equal(created.length,1);
  assert.equal(created[0].head_sha,'head-1');
  assert.equal(created[0].conclusion,'failure');
  assert.equal(calls.length,5);
});

for (const [eventName,payload] of [
  ['pull_request_target',{pull_request:{number:74}}],
  ['workflow_run',reviewerRun({pull_requests:[{number:74}]})],
]) test(`a Tier-A ${eventName} skips reviews and files and publishes success`,async()=>{
  const {evaluate}=require(file);
  const {github,calls,created}=policyClient(openPRs());
  await evaluate(github,{repo,eventName,payload});
  assert.equal(calls.filter(c=>['list','reviews','files'].includes(c.method)).length,0);
  assert.deepEqual(calls.filter(c=>c.method==='get').map(c=>c.pull_number),[74,74]);
  assert.equal(calls.length,4);
  assert.equal(created[0].conclusion,'success');
});

test('malformed, ambiguous or unrelated reviewer completions refuse before API calls',async()=>{
  const {evaluate}=require(file);
  const payloads=[
    {},reviewerRun({pull_requests:undefined}),reviewerRun({pull_requests:[]}),
    reviewerRun({pull_requests:[{number:1},{number:2}]}),
    reviewerRun({path:'.github/workflows/untrusted.yml'}),
    reviewerRun({path:'.github/workflows/tier-b-trigger.yml'}),
    triggerRun({path:'.github/workflows/tier-b-review.yml'}),
    reviewerRun({name:'Other review'}),reviewerRun({event:'workflow_dispatch'}),
    reviewerRun({status:'in_progress'}),{...reviewerRun(),action:'requested'},
    ...[undefined,0,-1,'not-a-number',1.5].map(number=>reviewerRun({pull_requests:[{number}]})),
  ];
  for(const payload of payloads) {
    const {github,calls}=policyClient(openPRs());
    await assert.rejects(evaluate(github,{repo,eventName:'workflow_run',payload}),/required/);
    assert.equal(calls.length,0);
  }
});

test('a stale reviewer run cannot approve the PR current head',async()=>{
  const {evaluate}=require(file);
  const {github,created}=policyClient(openPRs());
  github.rest.pulls.listReviews=async()=>[
    {id:1,user:{login:'claude[bot]'},state:'APPROVED',commit_id:'stale',body:'Reviewed head stale'}];
  const payload=reviewerRun({head_sha:'stale',pull_requests:[{number:1,head:{sha:'stale'}}]});
  await evaluate(github,{repo,eventName:'workflow_run',payload});
  assert.equal(created[0].head_sha,'head-1');
  assert.equal(created[0].conclusion,'failure');
  github.rest.pulls.listReviews=async()=>[
    {id:2,user:{login:'claude[bot]'},state:'APPROVED',commit_id:'head-1',body:'Reviewed head head-1'}];
  await evaluate(github,{repo,eventName:'workflow_run',payload});
  assert.equal(created.at(-1).head_sha,'head-1');
  assert.equal(created.at(-1).conclusion,'success');
});

test('a 74-PR sweep stays linear and never refreshes or reads review scope for Tier A',async()=>{
  const {evaluate}=require(file);
  const {github,calls,created}=policyClient(openPRs());
  await evaluate(github,{repo,eventName:'schedule',payload:{}});
  assert.equal(calls.filter(c=>c.method==='list').length,2);
  assert.equal(calls.filter(c=>c.method==='get').length,12);
  assert.equal(calls.filter(c=>c.method==='reviews').length,6);
  assert.equal(calls.filter(c=>c.method==='files').length,0);
  assert.ok(calls.filter(c=>c.pull_number).every(c=>c.pull_number<=6));
  assert.equal(created.length,74);
  assert.equal(created.filter(c=>c.conclusion==='failure').length,6);
  assert.equal(created.filter(c=>c.conclusion==='success').length,68);
  assert.equal(calls.length,168);
});

test('an unscoped event cannot accidentally sweep every open PR',async()=>{
  const {evaluate}=require(file);
  for (const pull_number of [undefined,0,-1,'not-a-number']) {
    const {github,calls}=policyClient(openPRs());
    await assert.rejects(evaluate(github,{repo,eventName:'repository_dispatch',payload:{client_payload:{pull_number}}}),/number is required/);
    assert.equal(calls.length,0);
  }
});

test('membership churn retries once, then fails every observed head',async()=>{
  const {evaluate}=require(file);
  let version=1,changes=0,gets=0;const created=[];
  const current=()=>({number:1,state:'open',user:{login:'author'},head:{sha:`head-${version}`},labels:[]});
  const github={rest:{pulls:{get:async()=>{gets++;return {data:current()};},list:()=>{},listReviews:()=>{},listFiles:()=>{}},
    checks:{listForRef:()=>{},create:async result=>created.push(result)}},
    paginate:async fn=>{
      if(fn===github.rest.pulls.list)assert.fail('event must not list PRs');
      if(fn===github.rest.checks.listForRef && changes<2){changes++;version++;}
      return [];
    }};
  await evaluate(github,{repo,eventName:'pull_request_target',payload:{pull_request:{number:1}}});
  assert.equal(gets,4,'one initial and one final read per attempt, at most two attempts');
  const latest=new Map(created.map(check=>[check.head_sha,check]));
  assert.deepEqual([...latest.keys()].sort(),['head-1','head-2','head-3']);
  assert.ok([...latest.values()].every(check=>check.conclusion==='failure'));
});

test('the workflow uses a half-hour sweep, never pull_request_target, and keeps per-PR events from coalescing each other',()=>{
  const workflowsDir=path.resolve(__dirname,'../../.github/workflows');
  const workflow=fs.readFileSync(path.join(workflowsDir,'tier-b.yml'),'utf8');
  const trigger=fs.readFileSync(path.join(workflowsDir,'tier-b-trigger.yml'),'utf8');
  assert.doesNotMatch(workflow,/pull_request_review:/);
  assert.doesNotMatch(workflow,/^\s*pull_request_target:/m,'pull_request_target poisons head_sha check-suite (#12957/#12873)');
  assert.match(workflow,/workflow_run:\n\s+workflows: \[Tier-B review, Tier-B policy trigger\]\n\s+types: \[completed\]/);
  assert.match(workflow,/ref: \$\{\{ github.event.repository.default_branch \}\}/);
  assert.match(workflow,/persist-credentials: false/);
  assert.match(workflow,/cron: '\*\/30 \* \* \* \*'/);
  assert.match(workflow,/cancel-in-progress: false/);
  assert.ok(workflow.includes("github.event.workflow_run.pull_requests[0].number || github.event.client_payload.pull_number || github.event.inputs.pull_number || 'sweep'"));
  assert.match(workflow,/pull_number:\s+description: Pull request to evaluate\s+required: true\s+type: number/);

  // Trigger workflow must stay on pull_request with zero permissions and no checkout.
  assert.match(trigger,/on:\n\s+pull_request:\n\s+types: \[opened, synchronize, reopened, labeled, unlabeled, ready_for_review, edited\]/);
  assert.match(trigger,/permissions: \{\}/);
  assert.match(trigger,/cancel-in-progress: false/);
  assert.doesNotMatch(trigger,/actions\/checkout/);
  assert.doesNotMatch(trigger,/^\s*pull_request_target:/m);

  // No workflow in .github/workflows/ may declare a pull_request_target trigger,
  // or it can race ahead of push/pull_request and capture checks.create.
  for (const name of fs.readdirSync(workflowsDir)) {
    if (!name.endsWith('.yml') && !name.endsWith('.yaml')) continue;
    const text=fs.readFileSync(path.join(workflowsDir,name),'utf8');
    assert.doesNotMatch(text,/^\s*pull_request_target:/m,`${name} must not trigger on pull_request_target`);
  }
});

// #16990: GitHub stamps a review with the PR's head at the moment the review is
// submitted. A push that lands while the reviewer is still reading an older commit
// therefore carries that commit's verdict onto the new head.
test('a verdict stamped onto a newer push does not approve it',()=>{
  const {verdict,reviewNamesHead}=require(file);
  const older='53928e3182134934e7f74f0afd5ee5e8e4f415a4', newer='4357df1e47bd811b09efe048a20666ee6885b5d4';
  const pr={user:{login:'author'},head:{sha:newer},labels:[{name:'tier-b'}]};
  const bot=(id,state,commit_id,body)=>({id,user:{login:'claude[bot]'},state,commit_id,body});
  // The race as it happened: read at the older head, submitted after the push.
  const raced=bot(1,'APPROVED',newer,`Tier-B review at ${older} (head verified unchanged).\n\nVerified:\n- Scope`);
  const refused=verdict(pr,[raced]);
  assert.equal(refused.conclusion,'failure');
  assert.match(refused.summary,/first line does not name this head/);
  assert.match(refused.summary,/tier-b requires claude\[bot\] approval of the current head/);
  // The same review while the head it names is still the head: an approval.
  assert.equal(verdict({...pr,head:{sha:older}},[{...raced,commit_id:older}]).conclusion,'success');
  // A real review of the new head, after the raced one, approves it.
  assert.equal(verdict(pr,[raced,bot(2,'APPROVED',newer,`Reviewed head ${newer}.`)]).conclusion,'success');
  // The stamp never stands in for the first line, and the first line never for the stamp.
  for (const [why,body] of [
    ['no body',undefined],['an empty body',''],['no commit named','Looks good to me.'],
    ['the head named on a later line only',`Approved.\nReviewed head ${newer}.`],
    ['an abbreviation of the older head',`Reviewed head ${older.slice(0,10)} (unmoved).`],
    ['fewer than seven characters',`Reviewed head ${newer.slice(0,6)}.`],
    ['the head with one character changed',`Reviewed head ${newer.slice(0,39)}0.`],
    ['the head with a character appended',`Reviewed head ${newer}a.`],
    ['a stretch from the middle of the head',`Reviewed head ${newer.slice(5,20)}.`],
    ['the end of the head',`Reviewed head ${newer.slice(-12)}.`],
  ]) assert.equal(verdict(pr,[bot(1,'APPROVED',newer,body)]).conclusion,'failure',why);
  assert.equal(verdict(pr,[bot(1,'APPROVED',older,`Reviewed head ${newer}.`)]).conclusion,'failure','named but stamped elsewhere');
  // How the reviewer has in fact written it: full or abbreviated, any case, any wording.
  for (const body of [
    `Reviewed head ${newer}.`,`Reviewed head ${newer}`,`Tier-B review at head ${newer.slice(0,10)}: approve. Head verified unmoved.`,
    `Verified at head ${newer.slice(0,12)} (unmoved).`,`Approve at ${newer.slice(0,7)}.`,`**Reviewed head \`${newer.toUpperCase()}\`**`,
    `\n\n  Reviewed head ${newer} (unchanged at review time).\r\nVerified:`,
  ]) {
    assert.equal(reviewNamesHead({body},newer),true,body);
    assert.equal(verdict(pr,[bot(1,'APPROVED',newer,body)]).conclusion,'success',body);
  }
  assert.equal(reviewNamesHead({body:`Reviewed head ${newer}.`},''),false);
  assert.equal(reviewNamesHead(undefined,newer),false);
  // A request for changes stamped at the head still blocks, whatever its first line says.
  assert.equal(verdict(pr,[bot(1,'APPROVED',newer,`Reviewed head ${newer}.`),bot(2,'CHANGES_REQUESTED',newer,`Reviewed head ${older}.`)]).conclusion,'failure');
});

test('the review workflow reads a verdict by the same rule in all three of its checks',()=>{
  const {reviewNamesHead}=require(file);
  const review=fs.readFileSync(path.resolve(__dirname,'../../.github/workflows/tier-b-review.yml'),'utf8');
  const copies=[...review.matchAll(/^ +const namesHead = ([\s\S]*?toLowerCase\(\)\)\)\));\n/gm)].map(m=>m[1]);
  assert.equal(copies.length,3,'select, recheck and submitted each carry the rule');
  assert.equal(new Set(copies.map(c=>c.replace(/\s+/g,' '))).size,1,'the three copies are the same text');
  assert.equal((review.match(/review\.commit_id === head && namesHead\(review, head\)/g)||[]).length,3);
  assert.equal((review.match(/review\.commit_id === head/g)||[]).length,3,'no check reads the stamp alone');
  const namesHead=new Function(`return (${copies[0]});`)();
  const head='4357df1e47bd811b09efe048a20666ee6885b5d4', older='53928e3182134934e7f74f0afd5ee5e8e4f415a4';
  for (const body of [undefined,'','Looks good.',`Reviewed head ${head}.`,`Reviewed head ${older}.`,`Approve at ${head.slice(0,7)}.`,
    `Approve at ${head.slice(0,6)}.`,`Approved.\nReviewed head ${head}.`,`Reviewed head ${head.toUpperCase()}`,`Reviewed head ${head}a`,
    `Tier-B review at ${older} (head verified unchanged).`,'Reviewed head head-1','Reviewed head head',
    `Reviewed head ${head.slice(5,20)}.`,`Reviewed head ${head.slice(-12)}.`]) {
    for (const sha of [head,'head-1','head']) {
      assert.equal(namesHead({body},sha),reviewNamesHead({body},sha),`${body} at ${sha}`);
    }
  }
  // The reviewer is told to write the line the checks read.
  assert.match(review,/Begin the review body with exactly this line: Reviewed head \$\{\{ steps\.select\.outputs\.head \}\}\./);
});
