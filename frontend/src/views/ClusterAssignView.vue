<script setup lang="ts">
import { ref, computed, onMounted } from "vue"
import { getJSON, postJSON, ApiError } from '../api/client'
import { toast } from '../stores/toasts'
import { confirm } from '../composables/useConfirm'

type Cluster = { cluster_id: number; size: number; mapped_person_id: number | null; map_space: string | null; vote_fraction: number | null; labeled_count: number | null; cohesion: number | null }
type Person = { id: number; name: string | null; item_count: number | null }
type Options = { space: string; run_id: number | null; clusters: Cluster[]; persons: Person[] }
type Preview = { space: string; run_id: number; cluster_id: number; cluster_size: number; person_id: number; person_name: string; total_live_faces: number; counts: { assign: number; reassign: number; already_target: number; already_queued: number; queued_conflict: number; duplicate_target_on_photo: number; blocked: number }; items: Array<{ face_id: number; photo_id: number; filename: string; time: number | null; action: string }> }

const space = ref("shared")
const options = ref<Options | null>(null)
const clusterId = ref<number | null>(null)
const personId = ref<number | null>(null)
const preview = ref<Preview | null>(null)
const loading = ref(false)
const busy = ref(false)
const result = ref<Record<string, unknown> | null>(null)

const selectedCluster = computed(() => options.value?.clusters.find(c => c.cluster_id === clusterId.value) ?? null)
const selectedPerson = computed(() => options.value?.persons.find(p => p.id === personId.value) ?? null)
const canPreview = computed(() => !!options.value?.run_id && clusterId.value != null && personId.value != null && !loading.value)

async function load(): Promise<void> {
  loading.value = true; preview.value = null; result.value = null
  try {
    options.value = await getJSON<Options>(`/api/cluster-assign/options?space=${space.value}`)
    if (options.value.clusters.length && clusterId.value == null) clusterId.value = options.value.clusters[0].cluster_id
    if (options.value.persons.length && personId.value == null) personId.value = options.value.persons.find(p => p.name?.trim())?.id ?? options.value.persons[0].id
  } catch (e) { toast((e as Error).message || "Не удалось загрузить список", "error") }
  finally { loading.value = false }
}

async function makePreview(): Promise<void> {
  if (!options.value?.run_id || clusterId.value == null || personId.value == null) return
  loading.value = true; result.value = null
  try {
    preview.value = await postJSON<Preview>("/api/cluster-assign/preview", { space: space.value, run_id: options.value.run_id, cluster_id: clusterId.value, person_id: personId.value })
  } catch (e) { toast((e as Error).message || "Не удалось построить предварительный план", "error") }
  finally { loading.value = false }
}

async function queue(): Promise<void> {
  if (!preview.value || preview.value.counts.blocked || preview.value.counts.queued_conflict || preview.value.counts.duplicate_target_on_photo) return
  const p = preview.value
  const ok = await confirm({ title: "Поставить весь кластер в очередь?", message: `Кластер ${p.cluster_id} → ${p.person_name} (#${p.person_id}). Будет создано заданий: назначить ${p.counts.assign}, переназначить ${p.counts.reassign}. Уже относящиеся к человеку лица будут пропущены (${p.counts.already_target}). Это пока не изменяет NAS: запись выполняется позже на странице Apply.`, okLabel: "Поставить в очередь" })
  if (!ok) return
  busy.value = true
  try {
    result.value = await postJSON<Record<string, unknown>>("/api/cluster-assign/queue", { space: p.space, run_id: p.run_id, cluster_id: p.cluster_id, person_id: p.person_id, confirm: true })
    toast("Задания добавлены в очередь Apply", "ok")
    await makePreview()
  } catch (e) {
    if (e instanceof ApiError && e.status === 428) toast("Требуется подтверждение", "error")
    else toast((e as Error).message || "Не удалось добавить задания", "error")
  } finally { busy.value = false }
}

onMounted(load)
</script>

<template>
  <div class="page cluster-assign-page">
    <section class="card">
      <h2>Назначение кластера человеку</h2>
      <p class="muted">Сначала строится предварительный план. После подтверждения лица добавляются в очередь Apply: уже имеющиеся у выбранного человека не дублируются, существующие назначения другим людям идут как переназначение.</p>
      <div class="ca-fields">
        <label>Пространство
          <select class="input" v-model="space" @change="clusterId = null; personId = null; load()">
            <option value="shared">Общее</option><option value="personal">Личное</option>
          </select>
        </label>
        <label>Кластер <span v-if="options?.run_id" class="muted">(запуск {{ options.run_id }})</span>
          <select class="input" v-model.number="clusterId" @change="preview = null; result = null">
            <option v-for="c in options?.clusters ?? []" :key="c.cluster_id" :value="c.cluster_id">#{{ c.cluster_id }} · {{ c.size }} лиц · {{ c.vote_fraction == null ? "—" : Math.round(c.vote_fraction * 100) + "% голосов" }}</option>
          </select>
        </label>
        <label>Назначить человеку
          <select class="input" v-model.number="personId" @change="preview = null; result = null">
            <option v-for="p in options?.persons ?? []" :key="p.id" :value="p.id">{{ p.name?.trim() || "Без имени" }} · #{{ p.id }} ({{ p.item_count ?? 0 }})</option>
          </select>
        </label>
      </div>
      <p v-if="selectedCluster" class="muted">Кластер #{{ selectedCluster.cluster_id }}: {{ selectedCluster.size }} лиц; согласие {{ selectedCluster.vote_fraction == null ? "—" : (selectedCluster.vote_fraction * 100).toFixed(1) + "%" }}; cohesion {{ selectedCluster.cohesion == null ? "—" : selectedCluster.cohesion.toFixed(3) }}.</p>
      <p v-if="selectedPerson" class="muted">Целевой человек: {{ selectedPerson.name || "Без имени" }} (#{{ selectedPerson.id }}).</p>
      <button class="btn" type="button" :disabled="!canPreview" @click="makePreview">{{ loading ? "Загрузка…" : "Проверить кластер" }}</button>
    </section>

    <section v-if="preview" class="card">
      <h3>Предварительный результат</h3>
      <p>{{ preview.total_live_faces }} лиц в {{ preview.cluster_size }}-м кластере · цель: {{ preview.person_name }} (#{{ preview.person_id }})</p>
      <div class="ca-counts">
        <div><strong>{{ preview.counts.assign }}</strong><span>Добавить</span></div>
        <div><strong>{{ preview.counts.reassign }}</strong><span>Переназначить</span></div>
        <div><strong>{{ preview.counts.already_target + preview.counts.already_queued }}</strong><span>Уже у цели / в очереди</span></div>
        <div><strong>{{ preview.counts.blocked + preview.counts.queued_conflict + preview.counts.duplicate_target_on_photo }}</strong><span>Заблокировано</span></div>
      </div>
      <p v-if="preview.counts.blocked" class="error">Есть лица без размеров фотографии. Для безопасности весь кластер заблокирован — сначала исправьте данные.</p>
      <p v-if="preview.counts.queued_conflict" class="error">{{ preview.counts.queued_conflict }} лиц уже имеют утверждённые задания для другого человека. Сначала разберите эти решения в Review.</p>
      <p v-if="preview.counts.duplicate_target_on_photo" class="error">{{ preview.counts.duplicate_target_on_photo }} лиц заблокировано: выбранный человек уже присутствует на другой области того же фото.</p>
      <p v-if="preview.counts.already_queued" class="muted">{{ preview.counts.already_queued }} лиц уже стоят в очереди этому человеку и не будут добавлены повторно.</p>
      <p class="muted">Ни одно фото не изменяется на этом этапе. После постановки в очередь используйте страницу Apply; переназначения потребуют включённого разрешения на reassign.</p>
      <button class="btn btn-primary" type="button" :disabled="busy || preview.counts.blocked || preview.counts.queued_conflict || preview.counts.duplicate_target_on_photo || preview.counts.assign + preview.counts.reassign === 0" @click="queue">{{ busy ? "Добавление…" : "Подтвердить и поставить в очередь" }}</button>
      <p v-if="result" class="muted">Очередь обновлена. Проверьте задания на странице Apply.</p>
      <details v-if="preview.items.length"><summary>Первые {{ preview.items.length }} лиц</summary><ul><li v-for="item in preview.items" :key="item.face_id">Лицо #{{ item.face_id }} · фото #{{ item.photo_id }} · {{ item.filename }} · {{ item.action }}</li></ul></details>
    </section>
  </div>
</template>

<style scoped>
.ca-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: var(--sp-3); margin: var(--sp-3) 0; }
.ca-fields label { display: grid; gap: var(--sp-1); }
.ca-counts { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: var(--sp-2); margin: var(--sp-3) 0; }
.ca-counts div { display: grid; gap: 3px; padding: var(--sp-2); border: 1px solid var(--border); border-radius: var(--radius); }
.ca-counts strong { font-size: var(--fs-lg); }
.ca-counts span { color: var(--text-2); font-size: var(--fs-sm); }
.error { color: var(--danger); }
</style>