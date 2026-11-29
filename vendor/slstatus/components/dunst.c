/* See LICENSE file for copyright and license details. */
#include <ctype.h>
#include <string.h>
#include <time.h>

#include <dbus/dbus.h>

#include "../slstatus.h"
#include "../util.h"

#define DUNST_NAME "org.freedesktop.Notifications"
#define DUNST_PATH "/org/freedesktop/Notifications"
#define DUNST_IFACE "org.dunstproject.cmd0"
#define DUNST_CALENDAR_APP "evolution-alarm-notify"
#define LATEST_MAX 24
#define LATEST_TTL 60

static DBusConnection *conn;
static int fd = -1;
static int valid;
static unsigned displayed;
static unsigned history;
static char latest[LATEST_MAX + 1];
static int latest_id = -1;
static struct timespec latest_since;
static char out[128];

static int
get_u32(const char *name, unsigned *value)
{
	DBusMessage *msg, *reply;
	DBusMessageIter iter, variant;
	DBusError err;
	dbus_uint32_t v;
	const char *iface = DUNST_IFACE;

	if (!(msg = dbus_message_new_method_call(DUNST_NAME, DUNST_PATH,
	                                         "org.freedesktop.DBus.Properties",
	                                         "Get")))
		return 0;

	if (!dbus_message_append_args(msg,
	                              DBUS_TYPE_STRING, &iface,
	                              DBUS_TYPE_STRING, &name,
	                              DBUS_TYPE_INVALID)) {
		dbus_message_unref(msg);
		return 0;
	}

	dbus_error_init(&err);
	reply = dbus_connection_send_with_reply_and_block(conn, msg, 1000, &err);
	dbus_message_unref(msg);
	if (!reply) {
		dbus_error_free(&err);
		return 0;
	}

	if (!dbus_message_iter_init(reply, &iter) ||
	    dbus_message_iter_get_arg_type(&iter) != DBUS_TYPE_VARIANT) {
		dbus_message_unref(reply);
		return 0;
	}
	dbus_message_iter_recurse(&iter, &variant);
	if (dbus_message_iter_get_arg_type(&variant) != DBUS_TYPE_UINT32) {
		dbus_message_unref(reply);
		return 0;
	}
	dbus_message_iter_get_basic(&variant, &v);
	*value = v;
	dbus_message_unref(reply);
	return 1;
}

static void
get_latest(char *dst, size_t size, int *id)
{
	DBusMessage *msg, *reply;
	DBusMessageIter iter, items, item, fields, variant;
	DBusError err;
	const char *body = NULL;
	const char *summary = NULL;
	const char *appname = NULL;
	int have_body = 0;
	int have_summary = 0;
	const char *src;
	size_t j = 0;
	int space = 0;

	dst[0] = '\0';
	*id = -1;
	if (!(msg = dbus_message_new_method_call(DUNST_NAME, DUNST_PATH,
	                                         DUNST_IFACE,
	                                         "NotificationListHistory")))
		return;

	dbus_error_init(&err);
	reply = dbus_connection_send_with_reply_and_block(conn, msg, 1000, &err);
	dbus_message_unref(msg);
	if (!reply) {
		dbus_error_free(&err);
		return;
	}

	if (!dbus_message_iter_init(reply, &iter) ||
	    dbus_message_iter_get_arg_type(&iter) != DBUS_TYPE_ARRAY) {
		dbus_message_unref(reply);
		return;
	}
	dbus_message_iter_recurse(&iter, &items);
	if (dbus_message_iter_get_arg_type(&items) != DBUS_TYPE_ARRAY) {
		dbus_message_unref(reply);
		return;
	}
	dbus_message_iter_recurse(&items, &item);
	if (dbus_message_iter_get_arg_type(&item) != DBUS_TYPE_DICT_ENTRY) {
		dbus_message_unref(reply);
		return;
	}

	do {
		const char *key = NULL;

		dbus_message_iter_recurse(&item, &fields);
		if (dbus_message_iter_get_arg_type(&fields) != DBUS_TYPE_STRING) {
			dbus_message_unref(reply);
			return;
		}
		dbus_message_iter_get_basic(&fields, &key);
		if (!dbus_message_iter_next(&fields) ||
		    dbus_message_iter_get_arg_type(&fields) != DBUS_TYPE_VARIANT) {
			dbus_message_unref(reply);
			return;
		}
		dbus_message_iter_recurse(&fields, &variant);
		if (key && strcmp(key, "id") == 0 &&
		    dbus_message_iter_get_arg_type(&variant) == DBUS_TYPE_INT32) {
			dbus_int32_t n;

			dbus_message_iter_get_basic(&variant, &n);
			*id = n;
		} else if (dbus_message_iter_get_arg_type(&variant) == DBUS_TYPE_STRING) {
			const char *val = NULL;
			dbus_message_iter_get_basic(&variant, &val);
			val = val ? val : "";
			if (key && strcmp(key, "body") == 0) {
				body = val;
				have_body = 1;
			} else if (key && strcmp(key, "summary") == 0) {
				summary = val;
				have_summary = 1;
			} else if (key && strcmp(key, "appname") == 0) {
				appname = val;
			}
		}
	} while (dbus_message_iter_next(&item) &&
	         dbus_message_iter_get_arg_type(&item) == DBUS_TYPE_DICT_ENTRY);

	if (appname && strcmp(appname, DUNST_CALENDAR_APP) == 0)
		src = "";
	else
		src = have_body ? body : (have_summary ? summary : "");
	while (*src && j + 1 < size) {
		unsigned char c = (unsigned char)*src++;

		if (isspace(c)) {
			if (j > 0)
				space = 1;
			continue;
		}
		if (space && j + 1 < size) {
			dst[j++] = ' ';
			space = 0;
		}
		dst[j++] = c;
	}
	dst[j] = '\0';
	dbus_message_unref(reply);
}

static int
latest_visible(void)
{
	struct timespec now;
	time_t age;

	if (!latest[0])
		return 0;
	if (clock_gettime(CLOCK_MONOTONIC, &now) < 0)
		return 1;
	age = now.tv_sec - latest_since.tv_sec;
	if (now.tv_nsec < latest_since.tv_nsec)
		age--;
	return age >= 0 && age < LATEST_TTL;
}

static int
refresh(void)
{
	unsigned d, h;
	char raw[sizeof(latest)];
	int id = -1;

	if (!conn)
		return 0;
	if (!get_u32("displayedLength", &d))
		return 0;
	if (!get_u32("historyLength", &h))
		return 0;

	displayed = d;
	history = h;
	raw[0] = '\0';
	if (displayed > 0 || history > 0)
		get_latest(raw, sizeof(raw), &id);

	if (displayed == 0 && history == 0) {
		latest_id = -1;
		latest[0] = '\0';
	} else if (id >= 0 && latest_id >= 0 && id < latest_id) {
		latest[0] = '\0';
	} else if (strcmp(raw, latest) != 0 || id != latest_id) {
		memcpy(latest, raw, sizeof(latest));
		latest_id = id;
		clock_gettime(CLOCK_MONOTONIC, &latest_since);
	}

	valid = 1;
	return 1;
}

int
dunst_init(void)
{
	DBusError err;
	const char *match =
	    "type='signal',"
	    "sender='" DUNST_NAME "',"
	    "path='" DUNST_PATH "',"
	    "interface='org.freedesktop.DBus.Properties',"
	    "member='PropertiesChanged',"
	    "arg0='" DUNST_IFACE "'";

	if (conn)
		return fd;

	dbus_error_init(&err);
	conn = dbus_bus_get(DBUS_BUS_SESSION, &err);
	if (!conn) {
		dbus_error_free(&err);
		return -1;
	}
	dbus_connection_set_exit_on_disconnect(conn, FALSE);

	dbus_bus_add_match(conn, match, &err);
	if (dbus_error_is_set(&err)) {
		dbus_error_free(&err);
		dbus_connection_unref(conn);
		conn = NULL;
		return -1;
	}
	dbus_connection_flush(conn);

	if (!dbus_connection_get_unix_fd(conn, &fd)) {
		dbus_connection_unref(conn);
		conn = NULL;
		fd = -1;
		return -1;
	}
	return fd;
}

int
dunst_dispatch(void)
{
	if (!conn)
		return -1;

	if (!dbus_connection_read_write_dispatch(conn, 0)) {
		dbus_connection_unref(conn);
		conn = NULL;
		fd = -1;
		valid = 0;
		return -1;
	}
	valid = 0;
	return fd;
}

const char *
dunst_notifications(const char *unused)
{
	(void)unused;

	if (!conn && dunst_init() < 0)
		return " ";
	if (!valid && !refresh()) {
		displayed = 0;
		history = 0;
		latest_id = -1;
		latest[0] = '\0';
	}

	if (displayed > 0) {
		if (latest_visible())
			esnprintf(out, sizeof(out), "N%u: %s │ ", displayed, latest);
		else
			esnprintf(out, sizeof(out), "N%u │ ", displayed);
	} else if (history > 0) {
		if (latest_visible())
			esnprintf(out, sizeof(out), "H%u: %s │ ", history, latest);
		else
			esnprintf(out, sizeof(out), "H%u │ ", history);
	} else {
		esnprintf(out, sizeof(out), " ");
	}

	return out;
}
