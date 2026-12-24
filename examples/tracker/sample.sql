-- Something to look at. Run it once, on empty tables, after schema/schema.sql.
-- Due dates are days from today, so one is always overdue and some are soon.
begin;
insert into projects (name) values
  ('Garden irrigation controller'), ('Village hall bookings'), ('Bread club website');
insert into issues (project, title, status, priority, due)
select (select key from projects where name = v.project), v.title, v.status, v.priority, date_trunc('day', now(), 'UTC') + v.days * interval '24 hours'
from (values
  ('Garden irrigation controller', 'Valve 3 stays open after a power cut', 2, 4, -2),
  ('Garden irrigation controller', 'Skip watering when rain is forecast', 1, 3, 5),
  ('Garden irrigation controller', 'Moisture sensor reads 0% below 4°C', 1, 3, null),
  ('Garden irrigation controller', 'Show last watering time on the display', 2, 2, null),
  ('Garden irrigation controller', 'Zone names longer than 12 characters are cut off', 1, 2, null),
  ('Garden irrigation controller', 'Log flow rate once a minute', 3, 2, null),
  ('Garden irrigation controller', 'Replace the "OK" beep with something quieter', 1, 1, null),
  ('Garden irrigation controller', 'Label the wiring inside the enclosure', 3, 1, null),
  ('Village hall bookings', 'Two groups can book the same evening', 2, 4, 1),
  ('Village hall bookings', 'Email the key holder the day before', 1, 2, null),
  ('Village hall bookings', 'Print a week view for the noticeboard', 3, 1, null),
  ('Bread club website', 'Ordering closes an hour early in winter', 1, 3, 9)
) as v (project, title, status, priority, days);
insert into issues (project, parent, title, status, priority, due)
select (select project from issues where title = v.parent), (select key from issues where title = v.parent), v.title, v.status, v.priority, date_trunc('day', now(), 'UTC') + v.days * interval '24 hours'
from (values
  ('Valve 3 stays open after a power cut', 'Repeat the fault on the bench', 3, 4, null),
  ('Valve 3 stays open after a power cut', 'Close every valve when power returns', 2, 4, 1),
  ('Valve 3 stays open after a power cut', 'Test with the pump running', 1, 2, 3),
  ('Show last watering time on the display', 'Keep the time after a restart', 3, 2, null),
  ('Show last watering time on the display', 'Fit it beside the zone name', 1, 1, null),
  ('Email the key holder the day before', 'Collect an address for each group', 2, 2, 4),
  ('Email the key holder the day before', 'Write the message', 1, 1, null)
) as v (parent, title, status, priority, days);
commit;
