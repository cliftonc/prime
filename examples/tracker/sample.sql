-- Something to look at. Run it once, on empty tables, after schema/schema.sql.
begin;
insert into projects (name) values
  ('Garden irrigation controller'), ('Village hall bookings'), ('Bread club website');
insert into issues (project, title, status, priority)
select p.key, v.title, v.status, v.priority
from (values
  ('Garden irrigation controller', 'Valve 3 stays open after a power cut', 2, 4),
  ('Garden irrigation controller', 'Skip watering when rain is forecast', 1, 3),
  ('Garden irrigation controller', 'Moisture sensor reads 0% below 4°C', 1, 3),
  ('Garden irrigation controller', 'Show last watering time on the display', 2, 2),
  ('Garden irrigation controller', 'Zone names longer than 12 characters are cut off', 1, 2),
  ('Garden irrigation controller', 'Log flow rate once a minute', 3, 2),
  ('Garden irrigation controller', 'Replace the "OK" beep with something quieter', 1, 1),
  ('Garden irrigation controller', 'Label the wiring inside the enclosure', 3, 1),
  ('Village hall bookings', 'Two groups can book the same evening', 2, 4),
  ('Village hall bookings', 'Email the key holder the day before', 1, 2),
  ('Village hall bookings', 'Print a week view for the noticeboard', 3, 1),
  ('Bread club website', 'Ordering closes an hour early in winter', 1, 3)
) as v (project, title, status, priority)
join projects p on p.name = v.project;
commit;
