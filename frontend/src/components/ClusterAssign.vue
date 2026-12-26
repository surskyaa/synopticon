<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { ApiError, getJSON, postJSON } from '../api/client'
import { toast } from '../stores/toasts'
import { confirm } from '../composables/useConfirm'

interface Cluster {
  cluster_id: number
  size: number
  members: number
  mapped_person_id: number | null
  map_space: string | null
  vote_fraction: number | null
  labeled_count: number | null
  cohesion: number | null
}
interface Person { id: number; name: string | null; item_count: number | null }
interface Preview {
  space: string; run_id: number; cluster_id: number; cluster_size: number
  person_id: number; person_name: string; total_live_faces: number
  counts: Record<string, number>
  items: Array<{face_id:number; photo_id:number; filename:string; action:string; time:number|null}>
}
const space = ref('shared')
const runId = ref<number | null>(null)
const clusterId = ref<number | null>(null)
const personId = ref<number | null>(null)
const clusters = ref<Cluster[]>([])
const persons = ref<Person[]>([])
const preview = ref<Preview | null>(null)
const loading = ref(false)
const busy = ref(false)
const error = ref('')

const selectedCluster = computed(() => clusters.value.find(c => c.cluster_id === clusterId.value))
const selectedPerson = computed(() => persons.value.find(p => p.id === personId.value))
const canPreview = computed(() => runId.value != null && clusterId.value != null && personId.value != null)

async function loadOptions(): Promise<void> {
  loading.value = true
  error.value = ''
  preview.value = null
  try {
    const [clusterData, personData] = await Promise.all([
      getJSON<{run_id:number|null;clusters:Cluster[]}>(`/api/cluster-assign/clusters?space=${space.value}`),
      getJSON<{persons:Person[]}>(`/api/cluster-assign/persons?space=${space.value}`),
    ])
    runId.value = clusterData.run_id
    clusters.value = clusterData.clusters
    persons.value = personData.persons
    clusterId.value = clusters.value[0]?.cluster_id ?? null
    if (personId.value == null || !persons.value.some(p => p.id === personId.value))
      personId.value = persons.value.find(p => (p.name || '').toLocaleLowerCase() === 'настя')?.id
        ?? persons.value[0]?.id ?? null
  } catch (e) {
    error.value = (e as Error).message || 'Не удалось загрузить список кластеров и людей'
  } finally {
    loading.value = false
  }
}

async function makePreview(): Promise<void> {
  if (!canPreview.value) return
  busy.value = true
  error.value = ''
  try {
    preview.value = await postJSON<Preview>('/api/cluster-assign/preview', {
      space: space.value, run_id: runId.value, cluster_id: clusterId.value, person_id: personId.value,
    })
  } catch (e) {
    error.value = (e as Error).message || 'Ошибка предварительной проверки'
    preview.value = null
  } finally {
    busy.value = false
  }
}

async function queueCluster(): Promise<void> {
  if (!preview.value) return
  const p = preview.value
  const c = p.counts
  if (c.blocked || c.queued_conflict || c.duplicate_target_on_photo) {
    toast('Есть заблокированные лица или конфликтующие решения. Сначала разберите их.', 'error')
    return
  }
  const ok = await confirm({
    title: 'Добавить кластер в очередь Apply?',
    message: `Кластер #${p.cluster_id} (запуск ${p.run_id}) → ${p.person_name || '#' + p.person_id}. Будет создано заданий: назначить ${c.assign || 0}, переназначить ${c.reassign || 0}. Уже назначенные этому человеку и уже поставленные в очередь лица будут пропущены. NAS сейчас не изменяется.`,
    okLabel: 'Добавить задания',
  })
  if (!ok) return
  busy.value = true
  try {
    const result = await postJSON<{queued:number;created:{assign:number;reassign:number};already_target:number}>(
      '/api/cluster-assign/queue',
      {space:space.value,run_id:p.run_id,cluster_id:p.cluster_id,person_id:p.person_id,confirm:true},
    )
    toast(`В очередь добавлено: ${result.created.assign} назначений и ${result.created.reassign} переназначений. Пропущено: ${result.already_target}.`, 'ok')
    await makePreview()
  } catch (e) {
    const message = e instanceof ApiError ? e.message : (e as Error).message
    error.value = message || 'Не удалось добавить задания'
  } finally {
    busy.value = false
  }
}

onMounted(loadOptions)
</script>

<template>
  <section class="card util-card cluster-assign">
    <h3>Назначить кластер человеку</h3>
    <p class="muted">
      Проверка и пакетное добавление всех лиц кластера в очередь. Существующие лица будут переназначены,
      новые — назначены; дубликаты не создаются. Изменения на NAS выполняются позже на странице Apply.
    </p>
    <div class="cluster-fields">
      <label>Пространство
        <select class="input" v-model="space" @change="loadOptions">
          <option value="shared">Shared</option>
          <option value="personal">Personal</option>
        </select>
      </label>
      <label>Запуск кластеризации
        <input class="input" :value="runId ?? 'нет данных'" disabled />
      </label>
      <label>Кластер
        <select class="input" v-model.number="clusterId" :disabled="loading || !clusters.length" @change="preview = null">
          <option v-for="c in clusters" :key="c.cluster_id" :value="c.cluster_id">
            #{{ c.cluster_id }} · {{ c.members }} лиц · cohesion {{ c.cohesion == null ? '—' : c.cohesion.toFixed(3) }}
          </option>
        </select>
      </label>
      <label>Кому назначить
        <select class="input" v-model.number="personId" :disabled="loading || !persons.length" @change="preview = null">
          <option v-for="p in persons" :key="p.id" :value="p.id">
            {{ p.name || 'Без имени' }} · ID {{ p.id }} · {{ p.item_count ?? 0 }} фото
          </option>
        </select>
      </label>
    </div>
    <div class="util-actions">
      <button class="btn" type="button" :disabled="!canPreview || busy || loading" @click="makePreview">
        {{ busy ? 'Проверка…' : 'Предварительная проверка' }}
      </button>
      <button class="btn btn-primary" type="button" :disabled="!preview || busy || preview.counts.blocked > 0 || preview.counts.queued_conflict > 0 || preview.counts.duplicate_target_on_photo > 0 || !(preview.counts.assign + preview.counts.reassign)" @click="queueCluster">
        Добавить в очередь
      </button>
    </div>
    <p v-if="error" class="cluster-error">{{ error }}</p>
    <p v-if="!loading && runId == null" class="muted">Нет запусков кластеризации для этого пространства. Сначала выполните Cluster.</p>
    <div v-if="preview" class="cluster-preview">
      <h4>Результат проверки: кластер #{{ preview.cluster_id }} → {{ preview.person_name || ('ID ' + preview.person_id) }}</h4>
      <div class="cluster-counts">
        <span>Всего: <b>{{ preview.total_live_faces }}</b></span>
        <span>Назначить: <b>{{ preview.counts.assign }}</b></span>
        <span>Переназначить: <b>{{ preview.counts.reassign }}</b></span>
        <span>Уже у этого человека: <b>{{ preview.counts.already_target }}</b></span>
        <span>Уже в очереди: <b>{{ preview.counts.already_queued }}</b></span>
        <span v-if="preview.counts.queued_conflict">Конфликт очереди: <b>{{ preview.counts.queued_conflict }}</b></span>\n        <span v-if="preview.counts.duplicate_target_on_photo">Дубликат человека на фото: <b>{{ preview.counts.duplicate_target_on_photo }}</b></span>
        <span v-if="preview.counts.blocked">Нет размеров фото: <b>{{ preview.counts.blocked }}</b></span>
      </div>
      <p class="muted">Ниже первые {{ preview.items.length }} лиц из кластера. Полная операция учитывает все {{ preview.total_live_faces }}.</p>
      <div class="cluster-table-wrap">
        <table class="cluster-table">
          <thead><tr><th>Face ID</th><th>Photo ID</th><th>Файл</th><th>Действие</th></tr></thead>
          <tbody>
            <tr v-for="item in preview.items" :key="item.face_id">
              <td>{{ item.face_id }}</td><td>{{ item.photo_id }}</td><td>{{ item.filename || '—' }}</td><td>{{ item.action }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="cluster-warning">
        Переназначения попадут в очередь как reassign. На странице Apply для их записи должно быть включено разрешение на переназначения.
        Перед запуском убедитесь, что синхронизация с NAS выполнена недавно.
      </p>
    </div>
  </section>
</template>

<style scoped>
.cluster-fields { display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:var(--sp-3); margin:var(--sp-3) 0; }
.cluster-fields label { display:flex; flex-direction:column; gap:var(--sp-1); font-size:var(--fs-sm); }
.cluster-error { color:var(--danger); }
.cluster-preview { margin-top:var(--sp-3); }
.cluster-counts { display:flex; flex-wrap:wrap; gap:var(--sp-2) var(--sp-4); margin:var(--sp-2) 0; }
.cluster-table-wrap { max-height:320px; overflow:auto; }
.cluster-table { width:100%; border-collapse:collapse; font-size:var(--fs-sm); }
.cluster-table th,.cluster-table td { text-align:left; padding:var(--sp-1) var(--sp-2); border-bottom:1px solid var(--border-soft); }
.cluster-warning { color:var(--warn); font-size:var(--fs-sm); margin-top:var(--sp-3); }
</style>
