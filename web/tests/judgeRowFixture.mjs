import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { AgentPolicies } from '../src/AgentPolicies'
import { RackApiProvider } from '../src/rack'

const root = createRoot(document.body.appendChild(document.createElement('main')))
const catalog = {
  models: [{ model: 'fixture/expert', name: 'Fixture Expert' }],
  configurations: [{ policy: 'max', model: 'fixture/expert' }], pins: [],
}

export function load(props, judge, policy_errors) {
  const api = { events: { dispatch: async action => action.type === 'models.load'
    ? catalog : { policies: { judge }, policy_errors } } }
  root.render(createElement(RackApiProvider, { api }, createElement(AgentPolicies, {
    ...props, key: props.roleFilter ?? props.level ?? 'all',
  })))
}
