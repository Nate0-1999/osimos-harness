import type { RackModuleId, RackSelection } from './rack'
import { moduleAvailable } from './memoryAvailable.ts'

export function rackDrawerModule(selection: RackSelection): RackModuleId | null {
  if (selection?.kind !== 'module' || !moduleAvailable(selection.id)) return null
  return selection.id === 'thread_end' || selection.id === 'palace_queue' ||
    selection.id === 'model_device' || selection.id === 'gate'
    ? selection.id
    : null
}

export function rackModuleSelectionIsOpen(
  selection: RackSelection,
  moduleId: RackModuleId,
): boolean {
  return selection?.kind === 'module' && selection.id === moduleId
}
