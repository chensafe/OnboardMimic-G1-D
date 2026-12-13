// G1-D shares the Lab task form, Collector state and recording buttons.
(async () => {
  const $ = id => document.getElementById(id);
  const task = $('collection-task'), goal = $('episode-task'), name = $('task-name'), person = $('task-collector');
  const steps = document.createElement('input'), stepLabel = document.createElement('label');
  steps.id = 'steps'; steps.maxLength = 500;
  stepLabel.append('操作步骤', steps);
  document.querySelector('.task-fields').append(stepLabel);
  const shortcut = document.createElement('button');
  shortcut.id = 'shortcut'; shortcut.disabled = true;
  document.querySelector('.episode-actions').append(shortcut);
  const labels = {idle:'就绪',arming:'等待首帧',recording:'● 正在录制',stopping:'正在保存原始帧',review:'待确认',saved:'已留存',discarded:'已留存失败记录',failed:'采集异常'};
  let token, status, previous, audio, taskList, history, message = '', sending = false;
  function captions() {
    $('episode-discard').textContent = '标记失败并保留';
    $('episode-save').textContent = '标记成功';
    goal.previousElementSibling.textContent = '任务目标（必填）';
    goal.placeholder = '例如：把红杯放入托盘';
    document.querySelector('.collection-intro').textContent = '确认任务后开始示教。失败记录会保留，只有检查通过的成功记录可以导出。';
  }
  captions();
  document.addEventListener('lab-language-change', captions);
  function fields() {
    return {task_id:task.value,task_name:name.value,task_description:goal.value,steps:steps.value,collector_name:person.value};
  }
  function choose() {
    const selected = status?.tasks.find(row=>row.id===task.value);
    for (const [field,value] of [[name,selected?.name],[goal,selected?.description],[steps,selected?.steps]]) {
      field.value = value || ''; field.readOnly = !!selected;
    }
  }
  task.onchange = choose;
  $('task-new').onclick = () => {task.value=''; choose(); name.focus();};
  function notify(start) {
    if (!audio || audio.state!=='running') return;
    const osc = audio.createOscillator(), gain = audio.createGain();
    osc.frequency.value = start ? 880 : 440;
    osc.connect(gain); gain.connect(audio.destination);
    gain.gain.setValueAtTime(.08,audio.currentTime);
    gain.gain.exponentialRampToValueAtTime(.001,audio.currentTime+.18);
    osc.start(); osc.stop(audio.currentTime+.2);
  }
  async function command(action, extra={}) {
    if (sending) return;
    sending = true;
    try {
      if (window.AudioContext) { audio ||= new AudioContext(); audio.resume(); }
      const response = await fetch('/api/collection',{method:'POST',headers:{'X-Control-Token':token,'Content-Type':'application/json'},body:JSON.stringify({action,...extra})});
      const s = await response.json();
      if (!response.ok) throw Error(s.error);
      message = '';
      render(s);
      if (['start','controller_input'].includes(action) && s.task_id) { task.value=s.task_id; choose(); }
    } catch(e) {message = String(e); $('collection-error').textContent = message;}
    finally {sending = false;}
  }
  for (const action of ['start','stop','save','discard']) $('episode-'+action).onclick = () => command(action,action==='start'?fields():{});
  shortcut.onclick = () => command('controller_input',status.controllers.enabled?{enabled:false}:{enabled:true,...fields()});
  function records(s) {
    const key = JSON.stringify([s.records,s.exports,s.pending,s.state]);
    if (key === history) return;
    history = key;
    const list = $('collection-exports'); list.replaceChildren();
    function button(label, click) {
      const b = document.createElement('button'); b.textContent = label; b.onclick = click; list.append(b);
    }
    if (['idle','saved','discarded'].includes(s.state)) for (const p of s.pending)
      button('复核中断记录 · '+p.task,()=>command('select',{id:p.id}));
    for (const row of s.records) {
      const label = document.createElement('label'), box = document.createElement('input');
      box.type='checkbox'; box.value=row.id; box.disabled=row.status!=='success';
      const result = {success:'成功',failed:'失败',review:'待复核'}[row.status];
      label.append(box,` ${row.task_name||row.task} / ${row.episode_index}　${result} · ${row.counts?.frames||0} 帧 · ${row.counts?.hz||0} Hz　${row.issues?.join(' ')||row.error||''}`);
      list.append(label,document.createElement('br'));
    }
    if (s.records.length) button('导出选中的示教',()=>command('export',{ids:[...list.querySelectorAll('input:checked')].map(b=>b.value)}));
    for (const job of s.exports) {
      const line = document.createElement('p');
      line.textContent = `${job.stage} · ${job.state}　${job.path||job.error||''} ${job.log||''}`;
      list.append(line);
      if (job.state==='failed') button('重试导出',()=>command('retry_export',{id:job.id}));
    }
  }
  function render(s) {
    if (s.capture_adapter!=='g1d-unifolm-v1') throw Error('采集会话不匹配');
    status = s;
    const idle = ['idle','saved','discarded'].includes(s.state), active = ['arming','recording'].includes(s.state);
    if (previous && (previous==='recording')!==(s.state==='recording')) notify(s.state==='recording');
    previous = s.state;
    const key = JSON.stringify(s.tasks);
    if (taskList!==key) {
      const current = taskList===undefined?s.task_id:task.value;
      taskList = key;
      task.replaceChildren(new Option('新任务',''), ...s.tasks.map(t=>new Option(t.name||t.description,t.id)));
      if (current) { task.value=current; choose(); }
    }
    $('collection-state').textContent=labels[s.state];
    $('collection-camera-state').textContent=`${s.root} · 可用 ${s.free_gib} GiB`;
    $('collection-robot-state').textContent=`已留存 ${s.records.length} 条 · 四路 JPEG · 目标 30 Hz`;
    $('collection-record-ready').textContent = (s.counts.sources||[]).map(([cmd,height])=>`移动来源 ${cmd} / 升降来源 ${height}`).join('　');
    $('collection-counts').textContent=`${s.elapsed_s} s · ${s.counts.frames||0} 帧　${(s.counts.issues||[]).join(' ')}`;
    $('collection-id').textContent=s.episode_index??'—';
    $('collection-error').textContent=message||s.error||s.controllers.error;
    shortcut.textContent=s.controllers.enabled?'关闭 A 键录制':'启用 A 键录制';
    shortcut.disabled=!s.controllers.configured||!idle;
    for(const field of [name,goal,steps,person,task,$('task-new')]) field.disabled=!idle||s.controllers.enabled;
    $('episode-start').disabled=!idle||!!s.pending.length||s.exports.some(j=>j.state==='running');
    $('episode-stop').disabled=!active;
    $('episode-save').disabled=s.state!=='review';
    $('episode-discard').disabled=!['review','failed'].includes(s.state);
    records(s);
    window.labCollectionUIReady = true;
  }
  async function poll() {
    try {
      if (!token) token=(await (await fetch('/api/session')).json()).token;
      const s=await (await fetch('/api/collection',{signal:AbortSignal.timeout(2000)})).json();
      if (!sending) render(s);
    } catch(e) { $('collection-error').textContent='采集服务连接异常 · '+e; }
    setTimeout(poll,300);
  }
  poll();
})();
