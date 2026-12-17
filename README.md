# Vikunja for Home Assistant

A Home Assistant custom integration for [Vikunja](https://vikunja.io), the open-source, self-hostable to-do app.

## Features

Home Assistant adds a service device for each Vikunja account and a todo list for each project of the account. A todo list shows the open tasks of the project and the tasks that were done in the last 7 days. You can:

- Add a task, with a due date (with or without a time) and a description.
- Rename a task, and change its due date and its description.
- Mark a task as done, or as not done again.
- Drag a task to another place in the list. The todo list has the order of the first list view of the project in Vikunja.
- Delete a task. Vikunja moves the task to its trash, and deletes it after 30 days.

The state of a todo list is the number of open tasks.

Each saved filter and the **Favorites** project also get a todo list. It shows the tasks of the list view of the filter, in the order of that view. You can change, complete and delete these tasks. You cannot add a task to a filter or move a task in it, because a filter has no project of its own. Calendars, event entities and sensors leave the filters out, so that no task counts twice.

Each project also has a calendar with the tasks that have dates:

- A task with a start date and an end date spans that period.
- A task with a due time is an event at that time, so that a calendar trigger fires at the due time.
- A task with a due date without a time is an all-day event.

The calendar is on while an event is active.

The account has three sensors:

- **Overdue tasks**: the open tasks with a due date in the past. A task with a due date without a time is overdue from the next day.
- **Tasks due today**: the open tasks that are due today.
- **Unread notifications**: the Vikunja notifications that you did not read, for example about a comment or a reminder. It needs the **notifications** permission read_all. Without it, the sensor is unavailable and the rest of the integration works.

Each project also has an event entity. It fires when Vikunja sends a [webhook](#webhooks) about a task of the project. The event types are:

- **Created**: a task was added.
- **Updated**: a task changed.
- **Completed**: an open task was marked as done.
- **Deleted**: a task was moved to the trash.
- **Restored**: a task came back from the trash.
- **Reminder**: a reminder of a task fired.
- **Overdue**: a task became overdue.

The event has the attributes `task_id`, `identifier`, `title`, `done` and `due`. The event entities show up after Home Assistant gets its first webhook from Vikunja. When the webhooks do not work, the integration removes them.

## Actions

### Add comment (`vikunja.add_comment`)

Adds a comment in Markdown to a task of a Vikunja todo list. Give the ID or the title of the task. For example, an automation can note when the washing machine finished. The API token needs the **tasks_comments** permission create.

### Create task (`vikunja.create_task`)

Creates a task in the project of a Vikunja todo list. It has the fields of the **To-do list: Add item** action, and also these fields:

- **Priority**: low, medium, high, urgent or do now.
- **Labels**: the titles of the labels to add. A title matches an existing label without regard to case. Vikunja creates a label that does not exist yet.
- **Reminders**: the dates and times at which Vikunja reminds you of the task.
- **Repeat interval** and **Repeat mode**: see [Repeating tasks](#repeating-tasks).
- **Assignees**: the usernames of the users to assign the task to.

The API token needs the **labels** permissions read_all and create, and the **tasks_labels** permission create, to add labels.

### Move to bucket (`vikunja.move_to_bucket`)

Moves a task to a bucket, or column, of the kanban view of its project. Give the ID or the title of the task, and the title of the bucket, for example "Doing". A move to the done bucket marks the task as done. In a saved filter, the task moves in the kanban view of its own project. The API token needs the **projects** permissions views_buckets and views_buckets_tasks_update.

### Repeating tasks

When you mark a repeating task as done, Vikunja marks it as not done again and moves its dates. The repeat mode sets how:

- **From the due date**: the dates move by the interval. Use this for a fixed schedule.
- **Monthly**: the dates move by one month. The interval does not apply.
- **From the completion date**: the dates become the moment that you complete the task, plus the interval. Use this for a task that must wait a full interval after you did it.

For example, this creates a task to change the sheets every two weeks:

```yaml
action: vikunja.create_task
target:
  entity_id: todo.john_inbox
data:
  item: Change the sheets
  due_date: "2026-12-12"
  repeat_interval:
    days: 14
  repeat_mode: from_completion
```

### Get tasks (`vikunja.get_tasks`)

Returns the tasks of Vikunja todo lists. Each task has its ID, identifier, title, description, done state, due date, priority, labels, assignees, reminders and repeats. The assignees are usernames. `repeat_interval` is in seconds, and `repeat_mode` is empty for a task that does not repeat. Use it in a script or an automation, for example to read the labels of the tasks that are due today.

### Update task (`vikunja.update_task`)

Changes a task of a Vikunja todo list. Give the ID or the title of the task, and at least one of these fields:

- **Priority**: low, medium, high, urgent or do now.
- **Labels**: the titles of all labels of the task. Labels that are not in the list are removed from the task. An empty list removes all labels.
- **Reminders**: all dates and times at which Vikunja reminds you of the task. An empty list removes all reminders.
- **Repeat interval** and **Repeat mode**: see [Repeating tasks](#repeating-tasks). An interval of zero stops the repeats.
- **Assignees**: the usernames of all users that the task is assigned to. An empty list removes all assignees.

To change labels, the API token also needs the **tasks_labels** permission update_bulk. To assign users, it needs the **other** permission users and the **tasks_assignees** permission update_bulk. A user must have access to the project of the task.

The integration polls Vikunja every minute. It also adds a webhook to each project in Vikunja, so that a change shows at once. See [Webhooks](#webhooks). Home Assistant adds a todo list for a new project, and removes the todo list of a project that you delete or archive. When you rename a project, the todo list gets the new name.

## Installation

### Marketplace

1. In Home Assistant, go to **Settings** > **Marketplace**.
2. Add `https://github.com/the-component-factory/vikunja` as a custom repository with the type **Integration**.
3. Install **Vikunja**.

### Manual

Copy `custom_components/vikunja` into the `custom_components` folder of your Home Assistant configuration. Then restart Home Assistant.

## Configuration

The integration uses an API token of a Vikunja user. To create one:

1. Open Vikunja and go to **Settings** > **API Tokens**.
2. Create a token. Give it these permissions:
   - **projects**: read_all.
   - **projects_views_tasks**: read_all, to read the order of the tasks.
   - **tasks**: read_all, read_one, create, update, delete and position.
   - **other**: user.
3. Copy the token. Vikunja shows it only once.

For [webhooks](#webhooks), also give the token the **projects_webhooks** permissions read_all, create and delete, and the **projects** permission update.

You can set an expiry date. Home Assistant asks for a new token when the token expires.

Then go to **Settings** > **Devices & services** > **Add integration** and select **Vikunja**. Enter:

- **URL**: the address of Vikunja, for example `http://192.168.1.2:3456`. If Vikunja runs in a subfolder, add it to the URL.
- **API token**: the token that you created.
- **Advanced settings** > **Verify SSL certificate**: turn this off if Vikunja uses HTTPS with a self-signed certificate.

To add the projects of more users, add the integration again with a token of each user.

To change the URL later, go to **Settings** > **Devices & services**, select **Vikunja**, select the three dots next to the entry, and then select **Reconfigure**.

## Webhooks

The integration adds a webhook to each top-level project in Vikunja. The webhook of a project also sends the changes of its child projects. When you remove the integration, it deletes its webhooks again.

The integration uses the first URL that Vikunja can reach, in this order:

1. The local URL of Home Assistant, from **Settings** > **System** > **Network**.
2. The external URL of Home Assistant, if you set one.
3. The cloud webhook URL, if Home Assistant Cloud is active.

To test a URL, the integration saves a project without changes. Vikunja then sends a webhook. If it does not arrive within 10 seconds, the integration tries the next URL. If the last URL fails too, the integration deletes the webhooks, logs a warning and only polls. The test runs each time the integration starts, and changes only the update time of the project. Without the **projects** update permission, the integration cannot test a URL and uses the last URL.

When Vikunja refuses to add the webhooks, for example because the token misses a permission, the integration also logs a warning and only polls. After you fix the problem, reload the integration.

By default, Vikunja does not send webhooks to private IP addresses, such as `192.168.1.2`. To get the webhooks on a local URL, set this option in Vikunja:

```yaml
outgoingrequests:
  allownonroutableips: true
```

Or set the environment variable `VIKUNJA_OUTGOINGREQUESTS_ALLOWNONROUTABLEIPS=true`. Then restart Vikunja.

Without webhooks, changes in Vikunja show in Home Assistant after the next poll, within a minute. Changes from Home Assistant show at once.

## Supported versions

The integration is built for Vikunja v2. It needs API tokens, which Vikunja has since v0.22.

## Use cases

- Add a task with your voice, for example "Add milk to Groceries".
- Show the open tasks of a project on a dashboard with the todo list card, and the tasks with dates on the calendar card.
- Get a notification when a task is due.
- Create a task when something in your home needs attention, for example when the filter of the air purifier is dirty.
- Get a notification when too many tasks are open.

## Examples

The entity IDs below are for an account named "John" with the projects "Inbox" and "Groceries". Your entity IDs use the names of your account and projects.

### Add a task when the washing machine is done

```yaml
automation:
  - alias: "Add a task to empty the washing machine"
    triggers:
      - trigger: state
        entity_id: sensor.washing_machine_status
        to: "finished"
    actions:
      - action: todo.add_item
        target:
          entity_id: todo.john_inbox
        data:
          item: "Empty the washing machine"
          due_datetime: "{{ (now() + timedelta(hours=1)).isoformat() }}"
```

### Create an urgent task when the air purifier filter is dirty

```yaml
automation:
  - alias: "Create a task to replace the filter"
    triggers:
      - trigger: state
        entity_id: binary_sensor.air_purifier_filter
        to: "on"
    actions:
      - action: vikunja.create_task
        target:
          entity_id: todo.john_inbox
        data:
          item: "Replace the filter of the air purifier"
          priority: urgent
          labels:
            - Home
          due_date: "{{ (now() + timedelta(days=2)).date() }}"
          reminders:
            - "{{ (now() + timedelta(days=1)).replace(hour=9, minute=0).isoformat() }}"
```

### Send a notification when a task is due

```yaml
automation:
  - alias: "Notify when a task in the inbox is due"
    triggers:
      - trigger: calendar
        event: start
        entity_id: calendar.john_inbox
    actions:
      - action: notify.notify
        data:
          message: "{{ trigger.calendar_event.summary }} is due."
```

### Send a notification when a task reminder fires

```yaml
automation:
  - alias: "Notify on a Vikunja reminder"
    triggers:
      - trigger: state
        entity_id: event.john_inbox
    conditions:
      - condition: state
        entity_id: event.john_inbox
        attribute: event_type
        state: reminder
    actions:
      - action: notify.notify
        data:
          message: "Reminder: {{ trigger.to_state.attributes.title }}"
```

### Send a notification when the inbox gets full

```yaml
automation:
  - alias: "Notify when the inbox has more than 10 tasks"
    triggers:
      - trigger: numeric_state
        entity_id: todo.john_inbox
        above: 10
    actions:
      - action: notify.notify
        data:
          message: "Your Vikunja inbox has {{ states('todo.john_inbox') }} open tasks."
```

## Limitations

- The todo lists show the tasks that were done in the last 7 days. Older done tasks stay in Vikunja.
- The calendars show the open tasks and the tasks done in the last 7 days. Older done tasks do not show.
- Vikunja keeps a task order for each view. The integration reads and changes the order of the first list view of each project. To read the order, it sends one request for each project at each poll.
- Vikunja always stores a due date with a time. A due date without a time becomes midnight in the time zone of Home Assistant. A task that is due at exactly midnight shows as a due date without a time.
- Vikunja stores descriptions as HTML. Home Assistant shows them as Markdown, and converts your Markdown to HTML. Checklists in a description become plain lists. Home Assistant sends the description only when you change it, so other changes keep the original HTML.
- The todo list of a saved filter shows the tasks that the list view of the filter shows. If that view hides done tasks, the todo list does not show them.
- The todo lists do not show labels, priorities, reminders, assignees or repeats. A change from Home Assistant keeps them. The **Create task** action sets labels, a priority and reminders on a new task.
- Vikunja has no unique ID. The integration identifies an account by its URL and its user. If you add the same account with two different URLs, Home Assistant adds it twice.

## Troubleshooting

### Failed to connect

Home Assistant cannot reach Vikunja. Do these checks:

1. Make sure that Vikunja runs. Open `<URL>/api/v1/info` in a browser. You must see a JSON reply with the version.
2. Make sure that the URL includes the port, for example `3456`, and the subfolder, if you use one.
3. If Vikunja uses HTTPS with a self-signed certificate, turn off **Verify SSL certificate** in the advanced settings.

### Invalid authentication

Vikunja rejected the API token. Do these checks:

1. Make sure that the token still exists and did not expire.
2. Make sure that the token has the permissions in [Configuration](#configuration).

If the token stops working after setup, Home Assistant asks you for a new token. Go to **Settings** > **Devices & services** and follow the prompt on the Vikunja card. The new token must belong to the same user.

## Removal

1. Go to **Settings** > **Devices & services** and select **Vikunja**.
2. Select the three dots next to the entry, and then select **Delete**.
3. Optional: to remove the integration files, go to **Settings** > **Marketplace**, open **Vikunja**, and select **Remove**. Then restart Home Assistant.
4. Optional: delete the API token in the settings of Vikunja.

Your projects and tasks stay in Vikunja.
