/* See LICENSE file for copyright and license details. */
const unsigned int interval = 1000;
static const char unknown_str[] = "n/a";
#define MAXLEN 2048

static const struct arg args[] = {
	{ hostname,    "%s ",       NULL },
	{ load_avg,    "L%s │ ",    NULL },
	{ run_command, "%s",        "dwm-cpu-temp" },
	{ run_command, "%s",        "dwm-gpu-temp" },
	{ cpu_perc,    "C%s%% │ ",  NULL },
	{ ram_perc,    "R%s%% │ ",  NULL },
	{ disk_perc,   "D%s%% │ ",  "/" },
	{ run_command, "%s",        "dwm-ip" },
	{ run_command, "%s",        "dwm-battery" },
	{ run_command, "%s",        "dwm-weather" },
	{ run_command, "%s",        "dwm-lang" },
	{ run_command, "%s",        "dwm-calendar" },
	{ dunst_notifications, "%s", NULL },
	{ datetime,    "%s",        "%a %F %T" },
};
