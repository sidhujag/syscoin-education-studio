// Passive educational source integrity, not an application/catalog execution.
// The current source delivery byte budget is 16,000; verify the full text
// fits before a reader is given a potentially incomplete teaching excerpt.
const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const sources=path.resolve(__dirname,'../sources');
test('Complete comparison source fits the 16,000-byte delivery budget',()=>{
  const bytes=fs.readFileSync(path.join(sources,'comparison.md'));
  assert.ok(bytes.length<=16000,'comparison.md exceeds delivery budget: '+bytes.length+' UTF-8 bytes');
  const full=bytes.toString('utf8'),bounded=bytes.subarray(0,16000).toString('utf8');
  assert.equal(bounded,full);
  assert.ok(bounded.includes('last durable ChainLock'));
  assert.ok(bounded.includes('after a finality safety failure are different problems'));
  assert.ok(bounded.trimEnd().endsWith('## Rollup economics and collateral'));
});
test('Comparison deployment note retains explicit phase and provenance',()=>{
  const full=fs.readFileSync(path.join(sources,'comparison.md'),'utf8');
  assert.ok(full.includes('Pinned upstream source: https://github.com/syscoin/sys-docs/blob/'));
  assert.match(full,/\*\*Studio note:\*\* PoDA row: pre-native only\./);
  assert.ok(full.includes('same-branch MTP'));
  assert.ok(full.includes('old omissions need checked bytes or authenticated covering finality'));
  assert.ok(full.includes('Use carrier-height rules'));
  assert.ok(fs.readFileSync(path.join(sources,'data-availability.md'),'utf8').includes('## Retention and replay'));
  assert.ok(fs.readFileSync(path.join(sources,'native-proofs.md'),'utf8').includes('## When a node can omit the bytes'));
});
