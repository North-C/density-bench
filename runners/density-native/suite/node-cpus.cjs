// Legacy Node test runners size their process pools from the host CPU list,
// ignoring sched_getaffinity. Expose the actual two CPUs assigned to this slot.
const os = require('os');
const fs = require('fs');
const mask = fs.readFileSync('/proc/self/status','utf8').match(/^Cpus_allowed_list:\s*([0-9,-]+)/m)[1];
const ids = mask.split(',').flatMap(part => {
  const [start, end=start] = part.split('-').map(Number);
  return Array.from({length:end-start+1}, (_,i)=>start+i);
});
const original=os.cpus;
os.cpus = () => {
  const all=original();
  return all.length<=ids.length ? all : ids.map(i=>all[i] || all[0]);
};
if (os.availableParallelism) {
  const num=os.availableParallelism;
  os.availableParallelism=()=>Math.min(num(), ids.length);
}
