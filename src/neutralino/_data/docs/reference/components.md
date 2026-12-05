# UI component reference

Generated from the UI contracts of this version.

## behaviours

### ui.Hotkeys

Non-visual keyboard shortcuts for the page it is on. Each binding ('mod+s', 'ctrl+k', 'escape') that is pressed emits a hotkey event whose value is the binding; 'mod' is Ctrl, or Cmd on macOS. Hidden (visible=False) or removed Hotkeys stop listening.

- props: `bindings`, `prevent_default`, `ignore_inputs`
- events: `on_hotkey`

## buttons

### ui.ActionIcon

Icon button. `icon` is a registry name (for example 'heart', 'trash'; see the renderer icon registry) and always set aria_label for screen readers.

- props: `icon`, `variant` (filled/light/outline/subtle/transparent/white/default/gradient), `color`, `size`, `radius`, `loading`, `disabled`
- events: `on_click`

### ui.ActionIconGroup

Joined row of action icons.

- props: `orientation` (horizontal/vertical)

### ui.Burger

Menu (hamburger) button; Python owns `opened` and toggles it on `click`.

- props: `opened`, `size`, `color`, `line_size`, `transition_duration`
- events: `on_click`

### ui.Button

Clickable button.

- props: `label`, `variant` (filled/light/outline/subtle/transparent/white/default/gradient), `color`, `size`, `radius`, `loading`, `disabled`, `full_width`, `type` (button/submit/reset)
- events: `on_click`
- slots: `left_section`, `right_section`

### ui.ButtonGroup

Joined row of buttons.

- props: `orientation` (horizontal/vertical)

### ui.CloseButton

Small close (x) button.

- props: `size`, `radius`, `disabled`, `icon_size`, `variant` (subtle/transparent/filled/light/outline/default)
- events: `on_click`

### ui.CopyButton

Button that copies `value` to the system clipboard through the page, then shows `copied_label` for `timeout` ms and fires `copy`. For writes without a user gesture use the native clipboard (Window.copy_text).

- props: `value`, `label`, `copied_label`, `timeout`, `variant` (filled/light/outline/subtle/transparent/white/default/gradient), `color`, `size`, `radius`, `disabled`
- events: `on_copy`
- slots: `left_section`

### ui.FileButton

Button that opens the page file chooser. `select` fires with a list of {name, size, type} (contents are never sent). For real paths use the native dialog (app.open_file / Window.pick_files).

- props: `label`, `accept`, `multiple`, `disabled`, `variant` (filled/light/outline/subtle/transparent/white/default/gradient), `color`, `size`, `radius`
- events: `on_select`

### ui.UnstyledButton

Clickable area without button styling; put any content inside.

- props: `disabled`
- events: `on_click`

## charts

### ui.AreaChart

Area chart (default, stacked, percent, split, stream) with typed series and gaps. append() streams points into a bounded history (max_points) in coalesced batches; None values are gaps.

- props: `data`, `data_key`, `series`, `with_x_axis`, `with_y_axis`, `with_legend`, `with_right_y_axis`, `x_axis_label`, `y_axis_label`, `right_y_axis_label`, `tick_line` (x/y/xy/none), `grid_axis` (x/y/xy/none), `stroke_dasharray`, `unit`, `text_color`, `grid_color`, `tooltip_animation_duration`, `reference_lines`, `reference_areas`, `reference_dots`, `with_brush`, `y_min`, `y_max`, `type` (default/stacked/percent/split/stream), `with_gradient`, `curve_type` (bump/linear/natural/monotone/step/stepBefore/stepAfter), `with_dots`, `stroke_width`, `fill_opacity`, `split_colors`, `split_offset`, `connect_nulls`, `with_point_labels`, `orientation` (horizontal/vertical), `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `max_points`, `animate`, `h`, `w`
- events: `on_point_click`, `on_legend_click`

### ui.BarChart

Bar chart (default, stacked, percent, waterfall) with typed series; bars with None values are skipped. append() streams points into a bounded history (max_points) in coalesced batches; None values are gaps.

- props: `data`, `data_key`, `series`, `with_x_axis`, `with_y_axis`, `with_legend`, `with_right_y_axis`, `x_axis_label`, `y_axis_label`, `right_y_axis_label`, `tick_line` (x/y/xy/none), `grid_axis` (x/y/xy/none), `stroke_dasharray`, `unit`, `text_color`, `grid_color`, `tooltip_animation_duration`, `reference_lines`, `reference_areas`, `reference_dots`, `with_brush`, `y_min`, `y_max`, `type` (default/stacked/percent/waterfall), `fill_opacity`, `cursor_fill`, `with_bar_value_label`, `min_bar_size`, `max_bar_width`, `bar_label_color`, `orientation` (horizontal/vertical), `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `max_points`, `animate`, `h`, `w`
- events: `on_point_click`, `on_legend_click`

### ui.BarsList

Ranked horizontal bars (name, value, optional color).

- props: `data`, `bars_label`, `value_label`, `bar_gap`, `min_bar_size`, `bar_height`, `bar_color`, `bar_text_color`, `auto_contrast`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `h`, `w`
- events: `on_bar_click`

### ui.BubbleChart

Bubble chart: x, y and bubble size (z) per row.

- props: `data`, `data_key`, `range`, `color`, `text_color`, `grid_color`, `label`, `with_tooltip`, `accessibility_layer`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `max_points`, `animate`, `h`, `w`

### ui.BulletChart

Bullet chart: a value against a target over qualitative ranges.

- props: `value`, `target`, `ranges`, `orientation` (horizontal/vertical), `label`, `bar_color`, `target_color`, `size`, `bar_size`, `target_ratio`, `target_size`, `with_tooltip`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `h`, `w`

### ui.CandlestickChart

OHLC candlestick chart; append() streams candles into a bounded history.

- props: `data`, `data_key`, `data_keys`, `labels`, `up_color`, `down_color`, `max_candle_width`, `candle_stroke_width`, `with_x_axis`, `with_y_axis`, `with_tooltip`, `tick_line` (x/y/xy/none), `grid_axis` (x/y/xy/none), `stroke_dasharray`, `unit`, `text_color`, `grid_color`, `x_axis_label`, `y_axis_label`, `tooltip_animation_duration`, `reference_lines`, `reference_areas`, `reference_dots`, `y_min`, `y_max`, `accessibility_layer`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `max_points`, `animate`, `h`, `w`
- events: `on_point_click`

### ui.CompositeChart

Mixes bar, line and area series on one chart (series[].type), optionally with a right y axis. append() streams points into a bounded history (max_points) in coalesced batches; None values are gaps.

- props: `data`, `data_key`, `series`, `with_x_axis`, `with_y_axis`, `with_legend`, `with_right_y_axis`, `x_axis_label`, `y_axis_label`, `right_y_axis_label`, `tick_line` (x/y/xy/none), `grid_axis` (x/y/xy/none), `stroke_dasharray`, `unit`, `text_color`, `grid_color`, `tooltip_animation_duration`, `reference_lines`, `reference_areas`, `reference_dots`, `with_brush`, `y_min`, `y_max`, `curve_type` (bump/linear/natural/monotone/step/stepBefore/stepAfter), `with_dots`, `stroke_width`, `connect_nulls`, `with_point_labels`, `with_bar_value_label`, `min_bar_size`, `max_bar_width`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `max_points`, `animate`, `h`, `w`
- events: `on_point_click`, `on_legend_click`

### ui.DonutChart

Donut chart of named, colored values with an optional centre label.

- props: `data`, `with_tooltip`, `with_legend`, `tooltip_animation_duration`, `stroke_color`, `label_color`, `padding_angle`, `with_labels`, `with_labels_line`, `size`, `stroke_width`, `start_angle`, `end_angle`, `tooltip_data_source` (segment/all), `labels_type` (value/percent/name), `thickness`, `chart_label`, `accessibility_layer`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `animate`, `h`, `w`
- events: `on_slice_click`, `on_legend_click`

### ui.FunnelChart

Funnel chart of named, colored stage values.

- props: `data`, `with_tooltip`, `with_legend`, `tooltip_animation_duration`, `stroke_color`, `label_color`, `size`, `stroke_width`, `with_labels`, `labels_position` (right/left/inside), `tooltip_data_source` (segment/all), `accessibility_layer`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `animate`, `h`, `w`
- events: `on_slice_click`, `on_legend_click`

### ui.GaugeChart

Gauge of a value between min and max, optional target and threshold sections.

- props: `value`, `min`, `max`, `target`, `sections`, `thickness`, `size`, `start_angle`, `end_angle`, `label`, `track_color`, `filled_color`, `target_color`, `target_size`, `round_caps`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `h`, `w`

### ui.Heatmap

Calendar heatmap of values per day (days absent from data are empty).

- props: `data`, `domain`, `start_date`, `end_date`, `with_month_labels`, `month_labels_position` (top/bottom), `month_labels`, `with_weekday_labels`, `weekday_labels`, `with_outside_dates`, `first_day_of_week`, `rect_size`, `gap`, `rect_radius`, `colors`, `weekdays_labels_width`, `months_labels_height`, `font_size`, `with_tooltip`, `split_months`, `with_legend`, `legend_labels`, `h`, `w`

### ui.LineChart

Line chart over records with typed series, gaps (None) and streaming appends. append() streams points into a bounded history (max_points) in coalesced batches; None values are gaps.

- props: `data`, `data_key`, `series`, `with_x_axis`, `with_y_axis`, `with_legend`, `with_right_y_axis`, `x_axis_label`, `y_axis_label`, `right_y_axis_label`, `tick_line` (x/y/xy/none), `grid_axis` (x/y/xy/none), `stroke_dasharray`, `unit`, `text_color`, `grid_color`, `tooltip_animation_duration`, `reference_lines`, `reference_areas`, `reference_dots`, `with_brush`, `y_min`, `y_max`, `type` (default/gradient), `gradient_stops`, `curve_type` (bump/linear/natural/monotone/step/stepBefore/stepAfter), `fill_opacity`, `with_dots`, `stroke_width`, `connect_nulls`, `with_point_labels`, `orientation` (horizontal/vertical), `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `max_points`, `animate`, `h`, `w`
- events: `on_point_click`, `on_legend_click`

### ui.MatrixChart

Matrix (cross-tab) of x/y cells with optional null (empty) cells.

- props: `data`, `x_labels`, `y_labels`, `domain`, `colors`, `cell_size`, `gap`, `cell_radius`, `with_tooltip`, `y_labels_width`, `x_labels_height`, `x_labels_position` (top/bottom), `font_size`, `empty_color`, `with_legend`, `legend_labels`, `with_x_labels`, `with_y_labels`, `x_labels_rotation`, `h`, `w`

### ui.PieChart

Pie chart of named, colored values.

- props: `data`, `with_tooltip`, `with_legend`, `tooltip_animation_duration`, `stroke_color`, `label_color`, `padding_angle`, `with_labels`, `with_labels_line`, `size`, `stroke_width`, `start_angle`, `end_angle`, `tooltip_data_source` (segment/all), `labels_type` (value/percent/name), `labels_position` (inside/outside), `accessibility_layer`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `animate`, `h`, `w`
- events: `on_slice_click`, `on_legend_click`

### ui.RadarChart

Radar chart over categories with typed series.

- props: `data`, `data_key`, `series`, `grid_color`, `text_color`, `with_polar_grid`, `with_polar_angle_axis`, `with_polar_radius_axis`, `with_tooltip`, `with_legend`, `with_dots`, `tooltip_animation_duration`, `accessibility_layer`, `animate`, `h`, `w`
- events: `on_legend_click`

### ui.RadialBarChart

Radial bar chart: one ring per named row.

- props: `data`, `data_key`, `bar_size`, `with_background`, `with_labels`, `with_legend`, `with_tooltip`, `empty_background_color`, `start_angle`, `end_angle`, `accessibility_layer`, `animate`, `h`, `w`
- events: `on_legend_click`

### ui.SankeyChart

Sankey diagram of index-based nodes and links.

- props: `data`, `height`, `node_width`, `node_padding`, `link_curvature`, `iterations`, `node_color`, `colors`, `link_color`, `link_opacity`, `with_tooltip`, `tooltip_animation_duration`, `text_color`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `animate`, `h`, `w`

### ui.ScatterChart

Scatter chart with one named, colored series of {x, y} points each.

- props: `data`, `data_key`, `unit`, `labels`, `point_labels` (x/y), `with_x_axis`, `with_y_axis`, `with_legend`, `with_tooltip`, `with_right_y_axis`, `tick_line` (x/y/xy/none), `grid_axis` (x/y/xy/none), `stroke_dasharray`, `text_color`, `grid_color`, `x_axis_label`, `y_axis_label`, `right_y_axis_label`, `tooltip_animation_duration`, `reference_lines`, `reference_areas`, `reference_dots`, `orientation` (horizontal/vertical), `y_min`, `y_max`, `accessibility_layer`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `animate`, `h`, `w`
- events: `on_legend_click`

### ui.Sparkline

Tiny trend chart over a list of numbers (None is a gap). append(*values) streams into a bounded history. 

- props: `data`, `color`, `with_gradient`, `fill_opacity`, `curve_type` (bump/linear/natural/monotone/step/stepBefore/stepAfter), `stroke_width`, `trend_colors`, `connect_nulls`, `max_points`, `animate`, `h`, `w`

### ui.SunburstChart

Sunburst of a nested name/value tree.

- props: `data`, `with_tooltip`, `tooltip_animation_duration`, `stroke_color`, `size`, `inner_radius`, `gap`, `start_angle`, `end_angle`, `with_labels`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `animate`, `h`, `w`

### ui.Treemap

Treemap of a nested name/value tree.

- props: `data`, `aspect_ratio`, `with_tooltip`, `tooltip_animation_duration`, `stroke_color`, `text_color`, `height`, `stroke_width`, `auto_contrast`, `value_format` (default/integer/one_decimal/two_decimals/percent/percent_value/compact/bytes/usd/eur), `animate`, `h`, `w`

### ui.WaffleChart

Waffle chart of named, colored segment counts.

- props: `data`, `rows`, `columns`, `total`, `gap`, `cell_radius`, `empty_color`, `with_tooltip`, `with_legend`, `legend_position` (top/bottom/left/right), `fill_direction` (left-to-right/right-to-left/top-to-bottom/bottom-to-top), `size`, `h`, `w`

## data

### ui.DataTable

Data table with typed columns (ui.Column) and stable row keys. Pass rows= for small local data or provider= (called with TableQuery offset/limit/sort/search/filters) for server data answered in bounded pages; only the visible page or virtual window is sent to the page. Sorting, per-column filters, search, selection, inline edit and row actions (ui.RowAction, optional confirm) are validated in Python.

- props: `columns`, `rows`, `row_key`, `page_size`, `total`, `selection` (none/single/multiple), `selected`, `searchable`, `striped`, `highlight_on_hover`, `loading`, `empty_text`, `row_actions`, `height`, `virtual`, `row_height`, `caption`
- events: `on_selection_change`, `on_row_click`, `on_row_action`, `on_cell_edit`, `on_sort`

## dates

### ui.Calendar

Month calendar without its own value: highlight `selected_dates`, mark days with `indicators`, react to `day_click`; `date` is the shown month (committed when the user navigates).

- props: `date`, `selected_dates`, `indicators`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `first_day_of_week`, `weekend_days`, `min_date`, `max_date`, `excluded_dates`, `hide_outside_dates`, `hide_weekdays`, `highlight_today`, `with_week_numbers`, `number_of_columns`, `columns_to_scroll`, `max_level` (month/year/decade), `default_level` (month/year/decade), `month_label_format`, `weekday_format`, `enable_keyboard_navigation`, `full_width`, `size` (xs/sm/md/lg/xl), `min_level` (month/year/decade)
- events: `on_date_change`, `on_day_click`

### ui.DateInput

Free-text date input with a calendar dropdown. The value is a `datetime.date` (or a `datetime.datetime` with `with_time=True`); text is parsed with `value_format`.

- props: `value`, `label`, `description`, `placeholder`, `error`, `name`, `required`, `disabled`, `read_only`, `clearable`, `radius`, `variant` (default/filled/unstyled), `value_format`, `with_time`, `fix_on_blur`, `allow_deselect`, `presets`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `first_day_of_week`, `weekend_days`, `min_date`, `max_date`, `excluded_dates`, `hide_outside_dates`, `hide_weekdays`, `highlight_today`, `with_week_numbers`, `max_level` (month/year/decade), `default_level` (month/year/decade), `month_label_format`, `weekday_format`, `enable_keyboard_navigation`, `size` (xs/sm/md/lg/xl)
- events: `on_change`

### ui.DatePicker

Inline calendar picker: one date, several dates (`type='multiple'`) or a range (`type='range'`, a (start, end) tuple). Values are `datetime.date`; min/max/excluded dates are checked again in Python.

- props: `type` (default/multiple/range), `value`, `date`, `indicators`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `first_day_of_week`, `weekend_days`, `min_date`, `max_date`, `excluded_dates`, `hide_outside_dates`, `hide_weekdays`, `highlight_today`, `with_week_numbers`, `number_of_columns`, `columns_to_scroll`, `max_level` (month/year/decade), `default_level` (month/year/decade), `month_label_format`, `weekday_format`, `enable_keyboard_navigation`, `full_width`, `size` (xs/sm/md/lg/xl), `allow_deselect`, `allow_single_date_in_range`, `presets`
- events: `on_change`, `on_date_change`

### ui.DatePickerInput

Button-like input opening a calendar dropdown; single, multiple or range selection of `datetime.date` values.

- props: `type` (default/multiple/range), `value`, `label`, `description`, `placeholder`, `error`, `name`, `required`, `disabled`, `read_only`, `clearable`, `radius`, `variant` (default/filled/unstyled), `value_format`, `dropdown_type` (popover/modal), `close_on_change`, `sort_dates`, `label_separator`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `first_day_of_week`, `weekend_days`, `min_date`, `max_date`, `excluded_dates`, `hide_outside_dates`, `hide_weekdays`, `highlight_today`, `with_week_numbers`, `number_of_columns`, `columns_to_scroll`, `max_level` (month/year/decade), `default_level` (month/year/decade), `month_label_format`, `weekday_format`, `enable_keyboard_navigation`, `size` (xs/sm/md/lg/xl), `allow_deselect`, `allow_single_date_in_range`, `presets`
- events: `on_change`

### ui.DateTimePicker

Date and time picker input (dropdown calendar + time). Values are `datetime.datetime` (a (start, end) tuple with `type='range'`); see `timezone`.

- props: `timezone`, `type` (default/range), `value`, `label`, `description`, `placeholder`, `error`, `name`, `required`, `disabled`, `read_only`, `clearable`, `radius`, `variant` (default/filled/unstyled), `value_format`, `dropdown_type` (popover/modal), `label_separator`, `with_seconds`, `default_time_value`, `presets`, `allow_single_date_in_range`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `first_day_of_week`, `weekend_days`, `excluded_dates`, `hide_outside_dates`, `hide_weekdays`, `highlight_today`, `with_week_numbers`, `number_of_columns`, `columns_to_scroll`, `max_level` (month/year/decade), `default_level` (month/year/decade), `month_label_format`, `weekday_format`, `enable_keyboard_navigation`, `size` (xs/sm/md/lg/xl), `min_date`, `max_date`
- events: `on_change`

### ui.InlineDateTimePicker

Inline calendar with time inputs and a submit button (`submit` event). Values are `datetime.datetime`; see `timezone`.

- props: `timezone`, `type` (default/range), `value`, `date`, `with_seconds`, `default_time_value`, `label_separator`, `presets`, `allow_single_date_in_range`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `first_day_of_week`, `weekend_days`, `excluded_dates`, `hide_outside_dates`, `hide_weekdays`, `highlight_today`, `with_week_numbers`, `number_of_columns`, `columns_to_scroll`, `max_level` (month/year/decade), `default_level` (month/year/decade), `month_label_format`, `weekday_format`, `enable_keyboard_navigation`, `full_width`, `size` (xs/sm/md/lg/xl), `min_date`, `max_date`
- events: `on_change`, `on_date_change`, `on_submit`

### ui.MaskedDateInput

Masked date input with separate day/month/year (and time) fields and an optional calendar dropdown. The value is a `datetime.date` (a `datetime.datetime` with `with_time=True`).

- props: `value`, `label`, `description`, `error`, `name`, `required`, `disabled`, `read_only`, `clearable`, `radius`, `variant` (default/filled/unstyled), `with_time`, `with_seconds`, `format` (24h/12h), `fields_order`, `date_separator`, `time_separator`, `with_dropdown`, `allow_deselect`, `size` (xs/sm/md/lg/xl), `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `first_day_of_week`, `weekend_days`, `min_date`, `max_date`, `excluded_dates`, `hide_outside_dates`, `highlight_today`
- events: `on_change`

### ui.MiniCalendar

Compact strip of days (`number_of_days`) starting at `date`; selecting a day commits it as a `datetime.date`.

- props: `value`, `date`, `number_of_days`, `min_date`, `max_date`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `size` (xs/sm/md/lg/xl), `month_label_format`
- events: `on_change`, `on_date_change`

### ui.MonthPicker

Inline month picker (single, multiple or range); values are `datetime.date` (first day of the month).

- props: `type` (default/multiple/range), `value`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `min_date`, `max_date`, `allow_deselect`, `allow_single_date_in_range`, `presets`, `size` (xs/sm/md/lg/xl), `full_width`, `number_of_columns`, `months_list_format`, `decade_label_format`, `date`
- events: `on_change`, `on_date_change`

### ui.MonthPickerInput

Input opening a month picker dropdown; values are `datetime.date`.

- props: `type` (default/multiple/range), `value`, `label`, `description`, `placeholder`, `error`, `name`, `required`, `disabled`, `read_only`, `clearable`, `radius`, `variant` (default/filled/unstyled), `value_format`, `dropdown_type` (popover/modal), `close_on_change`, `sort_dates`, `label_separator`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `min_date`, `max_date`, `allow_deselect`, `allow_single_date_in_range`, `presets`, `size` (xs/sm/md/lg/xl), `full_width`, `number_of_columns`, `months_list_format`, `decade_label_format`
- events: `on_change`

### ui.QuarterPicker

Inline quarter picker (single, multiple or range); values are `datetime.date` (first day of the quarter).

- props: `type` (default/multiple/range), `value`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `min_date`, `max_date`, `allow_deselect`, `allow_single_date_in_range`, `presets`, `size` (xs/sm/md/lg/xl), `full_width`, `number_of_columns`, `quarters_list_format`, `decade_label_format`, `date`
- events: `on_change`, `on_date_change`

### ui.QuarterPickerInput

Input opening a quarter picker dropdown; values are `datetime.date`.

- props: `type` (default/multiple/range), `value`, `label`, `description`, `placeholder`, `error`, `name`, `required`, `disabled`, `read_only`, `clearable`, `radius`, `variant` (default/filled/unstyled), `value_format`, `dropdown_type` (popover/modal), `close_on_change`, `sort_dates`, `label_separator`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `min_date`, `max_date`, `allow_deselect`, `allow_single_date_in_range`, `presets`, `size` (xs/sm/md/lg/xl), `full_width`, `number_of_columns`, `quarters_list_format`, `decade_label_format`
- events: `on_change`

### ui.TimeGrid

Grid of time slots (`data`); picking one commits it as a `datetime.time`. Busy slots go in `disable_time` (data, checked again in Python).

- props: `value`, `data`, `format` (24h/12h), `with_seconds`, `min_time`, `max_time`, `disable_time`, `allow_deselect`, `disabled`, `size` (xs/sm/md/lg/xl), `radius`
- events: `on_change`

### ui.TimeInput

Native time input; the value is a `datetime.time` (None when empty). `min_time`/`max_time` are checked again in Python.

- props: `value`, `label`, `description`, `placeholder`, `error`, `name`, `required`, `disabled`, `read_only`, `radius`, `variant` (default/filled/unstyled), `with_seconds`, `min_time`, `max_time`, `size` (xs/sm/md/lg/xl)
- events: `on_change`

### ui.TimePicker

Segmented time picker (hours/minutes[/seconds], 12h or 24h) with an optional dropdown and preset times; the value is a `datetime.time`.

- props: `value`, `label`, `description`, `error`, `name`, `required`, `disabled`, `read_only`, `clearable`, `radius`, `variant` (default/filled/unstyled), `format` (24h/12h), `with_seconds`, `min`, `max`, `hours_step`, `minutes_step`, `seconds_step`, `with_dropdown`, `presets`, `size` (xs/sm/md/lg/xl)
- events: `on_change`

### ui.TimeValue

Formatted time text (12h/24h, optional seconds) of a `datetime.time`.

- props: `value`, `format` (24h/12h), `with_seconds`

### ui.WeekPicker

Inline week picker (single, multiple or range); a week is its first day (`datetime.date`, depends on `first_day_of_week`).

- props: `type` (default/multiple/range), `value`, `date`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `first_day_of_week`, `weekend_days`, `min_date`, `max_date`, `excluded_dates`, `hide_outside_dates`, `hide_weekdays`, `highlight_today`, `with_week_numbers`, `number_of_columns`, `columns_to_scroll`, `max_level` (month/year/decade), `default_level` (month/year/decade), `month_label_format`, `weekday_format`, `enable_keyboard_navigation`, `full_width`, `size` (xs/sm/md/lg/xl), `allow_deselect`, `allow_single_date_in_range`, `presets`
- events: `on_change`, `on_date_change`

### ui.WeekPickerInput

Input opening a week picker dropdown; weeks are their first day (`datetime.date`).

- props: `type` (default/multiple/range), `value`, `label`, `description`, `placeholder`, `error`, `name`, `required`, `disabled`, `read_only`, `clearable`, `radius`, `variant` (default/filled/unstyled), `value_format`, `dropdown_type` (popover/modal), `close_on_change`, `sort_dates`, `label_separator`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `first_day_of_week`, `weekend_days`, `min_date`, `max_date`, `excluded_dates`, `hide_outside_dates`, `hide_weekdays`, `highlight_today`, `with_week_numbers`, `number_of_columns`, `columns_to_scroll`, `max_level` (month/year/decade), `default_level` (month/year/decade), `month_label_format`, `weekday_format`, `enable_keyboard_navigation`, `size` (xs/sm/md/lg/xl), `allow_deselect`, `allow_single_date_in_range`, `presets`
- events: `on_change`

### ui.YearPicker

Inline year picker (single, multiple or range); values are `datetime.date` (first day of the year).

- props: `type` (default/multiple/range), `value`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `min_date`, `max_date`, `allow_deselect`, `allow_single_date_in_range`, `presets`, `size` (xs/sm/md/lg/xl), `full_width`, `number_of_columns`, `years_list_format`, `decade_label_format`, `date`
- events: `on_change`, `on_date_change`

### ui.YearPickerInput

Input opening a year picker dropdown; values are `datetime.date`.

- props: `type` (default/multiple/range), `value`, `label`, `description`, `placeholder`, `error`, `name`, `required`, `disabled`, `read_only`, `clearable`, `radius`, `variant` (default/filled/unstyled), `value_format`, `dropdown_type` (popover/modal), `close_on_change`, `sort_dates`, `label_separator`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `min_date`, `max_date`, `allow_deselect`, `allow_single_date_in_range`, `presets`, `size` (xs/sm/md/lg/xl), `full_width`, `number_of_columns`, `years_list_format`, `decade_label_format`
- events: `on_change`

## display

### ui.Accordion

Expandable items. 'value' (the open item value, or a list when multiple=True) is owned by Python; user toggles emit change.

- props: `value`, `multiple`, `variant` (default/contained/filled/separated), `chevron_position` (left/right), `chevron_size`, `disable_chevron_rotation`, `transition_duration`, `radius`, `order`, `loop`, `keep_mounted`
- events: `on_change`

### ui.AccordionItem

An accordion item: 'label' is the control text, children are the panel.

- props: `value`, `label`, `icon`, `disabled`

### ui.Avatar

Image, initials (from 'name' with color='initials') or icon avatar.

- props: `text`, `src`, `alt`, `name`, `color`, `size`, `radius`, `variant` (filled/light/outline/transparent/white/default)

### ui.AvatarGroup

Overlapping group of avatars (add a '+N' Avatar for overflow).

- props: `spacing`

### ui.BackgroundImage

Container with a background image; content goes on top.

- props: `src`, `radius`, `h`, `w`

### ui.Collapse

Animated show/hide of its children; 'expanded' is controlled from Python.

- props: `expanded`, `orientation` (vertical/horizontal), `transition_duration`, `animate_opacity`, `keep_mounted`

### ui.ColorSwatch

Color sample; the click event makes it selectable.

- props: `color`, `size`, `radius`, `with_shadow`
- events: `on_click`

### ui.DataList

Label/value list; add DataListItem children.

- props: `orientation` (horizontal/vertical), `size`, `gap`, `with_divider`, `label_width`

### ui.DataListItem

One label/value row: 'label' is the label, children are the value.

- props: `label`

### ui.EmptyState

Placeholder for empty results: icon, title, description and an 'actions' slot.

- props: `title`, `description`, `icon`, `variant` (filled/light), `align` (left/center/right), `color`, `size`, `with_indicator_background`
- slots: `actions`

### ui.Image

Image with fit, radius and a fallback source. Use bundled assets or data URLs (no network needed).

- props: `src`, `alt`, `fallback_src`, `fit` (contain/cover/fill/none/scale-down), `radius`, `w`, `h`, `maw`

### ui.Indicator

Dot or label badge attached to a corner of its child.

- props: `label`, `color`, `size`, `radius`, `position` (top-start/top-center/top-end/middle-start/middle-center/middle-end/bottom-start/bottom-center/bottom-end), `offset`, `inline`, `with_border`, `disabled`, `processing`, `max_value`, `show_zero`

### ui.Marquee

Continuously scrolling content.

- props: `reverse`, `pause_on_hover`, `orientation` (horizontal/vertical), `repeat`, `duration`, `gap`, `fade_edges`, `fade_edge_size`

### ui.RollingNumber

Animated number display.

- props: `value`, `prefix`, `suffix`, `decimal_scale`, `fixed_decimal_scale`, `thousand_separator`, `decimal_separator`, `animation_duration`, `tabular_numbers`, `with_live_region`

### ui.Spoiler

Collapses tall content with a show/hide control. 'expanded' is owned by Python; the user's toggle emits change.

- props: `expanded`, `max_height`, `show_label`, `hide_label`, `transition_duration`
- events: `on_change`

### ui.ThemeIcon

Colored square/circle holding an Icon.

- props: `size`, `color`, `radius`, `variant` (filled/light/outline/default/transparent/white/gradient), `gradient`

### ui.Timeline

Vertical timeline; 'active' is the index of the last reached item.

- props: `active`, `align` (left/right), `bullet_size`, `line_width`, `color`, `radius`, `reverse_active`

### ui.TimelineItem

One timeline entry (bullet icon, title, body children).

- props: `title`, `bullet`, `opposite`, `color`, `radius`, `line_variant` (solid/dashed/dotted)

## editors

### ui.CodeEditor

Code editor (CodeMirror 6, bundled, offline): syntax highlighting for a curated language set loaded on demand, undo/redo history, search (Mod-F), bracket matching and a Mod-S save event. The document commits to Python after a pause or on blur; assigning value from Python replaces it while keeping the caret where possible.

- props: `value`, `language` (plain/python/javascript/typescript/jsx/tsx/json/markdown/html/css/sql/yaml), `read_only`, `line_numbers`, `tab_size`, `wrap`, `height`, `max_height`, `placeholder`, `label`, `description`, `error`, `name`, `required`, `debounce`
- events: `on_change`, `on_save`, `on_selection_change`, `on_focus`, `on_blur`

### ui.CodeHighlight

Read-only highlighted code with copy/expand controls. Highlighting uses the bundled CodeMirror grammars (no CDN, no network); it is a display, not an editor (see CodeEditor). inline=True renders an inline code span.

- props: `code`, `language` (plain/python/javascript/typescript/jsx/tsx/json/markdown/html/css/sql/yaml), `inline`, `with_copy_button`, `with_line_numbers`, `with_border`, `with_expand_button`, `default_expanded`, `max_collapsed_height`, `radius`, `background`, `code_color_scheme` (light/dark), `copy_label`, `copied_label`, `expand_code_label`, `collapse_code_label`

### ui.CodeHighlightTabs

Several highlighted files in tabs (read-only). value is the active tab index; the change event reports tab switches.

- props: `code`, `value`, `with_copy_button`, `with_line_numbers`, `with_border`, `with_expand_button`, `default_expanded`, `max_collapsed_height`, `radius`, `background`, `code_color_scheme` (light/dark), `copy_label`, `copied_label`, `expand_code_label`, `collapse_code_label`
- events: `on_change`

### ui.DiffViewer

Line diff of two texts (unified or split view) with word/char/line highlights; computed in the page from the two strings (no network).

- props: `previous_value`, `current_value`, `mode` (unified/split), `diff_method` (chars/words/lines), `context_lines`, `with_line_numbers`, `add_color`, `remove_color`

### ui.JsonViewer

Collapsible tree view of JSON-safe data with types, sizes, copy and line numbers. The select event carries the clicked path (list of keys); resolve the value from your own data.

- props: `value`, `root_name`, `default_expand_depth`, `max_display_length`, `with_types`, `with_size`, `with_copy`, `with_copy_button`, `with_quotes`, `with_key_quotes`, `collapse_strings_after_length`, `sort_keys`, `group_arrays_after_length`, `radius`, `font_size`, `indent_width`, `with_border`, `with_controls`, `all_expanded`, `with_line_numbers`, `with_chevrons`, `highlight_items`, `copy_label`, `copied_label`, `expand_all_label`, `collapse_all_label`
- events: `on_select`

### ui.Markdown

Renders GitHub-flavoured Markdown as sanitised HTML inside Typography styles: raw HTML in the source is filtered (no scripts, frames, styles, forms or inline event handlers), links are limited to http(s), mailto and #fragments and open in the system browser, images only from the app's own files.

- props: `markdown`, `typography`

### ui.MarkdownEditor

Markdown source editor (CodeMirror, markdown mode) with a live preview that is rendered from GitHub-flavoured Markdown and sanitised (no scripts, frames, inline event handlers or unsafe links). Commits like CodeEditor; Mod-S emits save.

- props: `value`, `mode` (edit/preview/split), `read_only`, `line_numbers`, `wrap`, `height`, `placeholder`, `label`, `description`, `error`, `name`, `required`, `debounce`
- events: `on_change`, `on_save`, `on_focus`, `on_blur`

### ui.RichTextEditor

Rich-text editor (Tiptap StarterKit with the Mantine toolbar). The content is HTML (or Tiptap JSON with output_format='json'), sanitised with DOMPurify on the way in and out; links are limited to http(s), mailto and #fragments, pasted HTML is filtered. Commits after a pause or on blur.

- props: `value`, `output_format` (html/json), `toolbar`, `read_only`, `variant` (default/subtle), `sticky_toolbar`, `min_height`, `label`, `description`, `error`, `name`, `required`, `debounce`
- events: `on_change`, `on_focus`, `on_blur`

## extension

### ui.CustomComponent

Mount an application-registered custom component (plain JS adapter or compiled React component loaded with add_js_module). props are passed as JSON; the component's emit(name, data) arrives as an 'event' with payload {name, data} (JSON, at most 256 KiB); send(name, data) calls its command(). Failures in the page are contained and arrive as 'error'.

- props: `component`, `props`
- events: `on_event`, `on_error`

### ui.Html

HTML content. trusted=True renders developer-authored markup as-is (scripts and inline handlers still cannot run under the page CSP); otherwise the markup is sanitized like Markdown (DOMPurify: no scripts, handlers, forms, inputs, media or inline styles; links only http(s), mailto or #) and its links open in the system browser, so user, AI or network content can neither run code nor navigate the app window.

- props: `html`, `trusted`

## extensions

### ui.Carousel

Slides (CarouselSlide children) scrolled with controls, indicators, drag or the arrow/Home/End keys. 'slide' is the active index: the page commits it with 'slide_change' and assigning it from Python scrolls there. Embla options are an allowlist of plain props (loop, align, drag_free, slides_to_scroll, contain_scroll, skip_snaps, duration).

- props: `slide`, `slide_size`, `slide_gap`, `height`, `orientation` (horizontal/vertical), `type` (media/container), `with_controls`, `with_indicators`, `with_keyboard_events`, `control_size`, `controls_offset`, `include_gap_in_size`, `loop`, `align` (start/center/end), `drag_free`, `slides_to_scroll`, `contain_scroll` (trimSnaps/keepSnaps/none), `skip_snaps`, `duration`
- events: `on_slide_change`

### ui.CarouselSlide

One slide of a Carousel; its children are the slide content. Size and gap come from the Carousel's slide_size/slide_gap.


### ui.DragDropList

Sortable list (or table when 'columns' is set) of 'items' ({key, label, description?, icon?, disabled?, cells?}). Items are reordered by pointer drag (whole row or the drag handle) or by keyboard (Space to lift, arrow keys to move, Space to drop, Escape to cancel); 'reorder' sends the new key order, which Python validates and stores. Assigning 'items' (or move()) reorders the page.

- props: `items`, `columns`, `with_handle`, `disabled`, `gap`, `with_border`, `label`
- events: `on_reorder`

### ui.Dropzone

Drop area (and in-page file chooser) for files. Python re-validates every file: count (max_files), size (max_size), type (accept MIME types, wildcards like 'image/*' or extensions like '.csv', checked against the file name) and the name itself (no path parts, control characters or reserved names). 'drop' carries the accepted files and the rejections; accepted file content is read on demand in bounded chunks (DroppedFile.read()), never as paths.

- props: `accept`, `max_size`, `max_files`, `multiple`, `disabled`, `loading`, `radius`, `accept_color`, `reject_color`, `activate_on_click`, `activate_on_drag`, `activate_on_keyboard`, `min_height`
- events: `on_drop`
- slots: `idle_content`, `accept_content`, `reject_content`

### ui.DropzoneFullScreen

Window-wide drop target shown while files are dragged over the window; same validation and 'drop' event as Dropzone.

- props: `accept`, `max_size`, `max_files`, `multiple`, `disabled`, `active`, `z_index`, `radius`, `accept_color`, `reject_color`
- events: `on_drop`
- slots: `idle_content`, `accept_content`, `reject_content`

### ui.EmojiPicker

Emoji grid with search, categories, skin tones and preview, using the emoji data bundled with the renderer (offline, no CDN). 'select' reports the picked emoji as {id, emoji, name}, validated in Python against the same data.

- props: `columns`, `emoji_size`, `size` (xs/sm/md/lg/xl), `with_search`, `with_category_nav`, `with_preview`, `with_skin_tone_selector`, `skin_tone`, `search_placeholder`, `categories`, `recent`, `auto_focus`
- events: `on_select`

### ui.EmojiPickerInput

Input whose value is an emoji id, picked from a popover EmojiPicker (bundled data). The value is committed on pick ('change'); Python accepts only known emoji ids.

- props: `value`, `label`, `description`, `error`, `placeholder`, `clearable`, `disabled`, `read_only`, `required`, `size` (xs/sm/md/lg/xl), `radius`, `close_on_select`, `name`
- events: `on_change`

### ui.EmojiPickerPopover

Opens an EmojiPicker (bundled data) in a popover from its child target (e.g. a button); 'select' reports the picked emoji like EmojiPicker.

- props: `close_on_select`, `columns`, `with_preview`, `with_skin_tone_selector`, `position` (bottom/top/left/right/bottom-start/bottom-end/top-start/top-end), `recent`
- events: `on_select`

### ui.Lightbox

Full-window image/video viewer over 'slides' ({src, alt?, caption?, thumb_src?} images or {type: 'video', src, poster?, label?}). 'opened' and 'index' are owned by Python; the arrows, thumbnails, swipes and the arrow keys commit 'index' ('index_change'); Escape or the close button sends 'close'. Sources are app assets (app.add_asset) or http(s) URLs.

- props: `opened`, `slides`, `index`, `with_thumbnails`, `with_zoom`, `with_fullscreen`, `with_navigation`, `with_keyboard_events`, `loop`, `close_on_click_outside`
- events: `on_close`, `on_index_change`

### ui.Notifications

Options of the window's notifications host while this component is mounted (one per page): position, limit (others queue), auto close, layout. Show notifications with Window.notify / update_notification / hide_notification / clean_notifications.

- props: `position` (top-left/top-right/top-center/bottom-left/bottom-right/bottom-center), `limit`, `auto_close`, `transition_duration`, `container_width`, `z_index`, `layout` (default/stacked), `with_auto_close_progress`, `allow_drag_dismiss`, `pause_reset_on_hover` (all/notification)

### ui.Spotlight

Command palette over the page, opened by its shortcut (default 'mod+k'), by Spotlight.open() or by assigning 'opened'. 'actions' are typed data ({id, label, description?, group?, keywords?, icon?, disabled?, hotkey?}); choosing one sends 'action' with its id (validated in Python). The query is filtered in the page (filter='page') or committed to Python ('query_change', debounced) which replaces 'actions' (filter='python').

- props: `opened`, `actions`, `query`, `filter` (page/python), `shortcut`, `limit`, `nothing_found`, `search_placeholder`, `highlight_query`, `close_on_action_trigger`, `clear_query_on_close`, `scrollable`, `max_height`, `debounce`
- events: `on_close`, `on_open`, `on_query_change`, `on_action`

## feedback

### ui.Alert

Highlighted message; 'text' or children are the body. With with_close_button the close icon sends 'close' (hide it with visible=False).

- props: `title`, `text`, `color`, `variant` (light/filled/outline/default/transparent/white), `radius`, `with_close_button`, `close_button_label`
- events: `on_close`
- slots: `icon`

### ui.Loader

Animated loading indicator.

- props: `type` (oval/bars/dots), `size`, `color`

### ui.Notification

Notification card shown inline (not a toast). Close icon sends 'close'.

- props: `title`, `text`, `color`, `radius`, `loading`, `with_border`, `with_close_button`
- events: `on_close`
- slots: `icon`

### ui.Progress

Linear progress bar: 'value' (0..100) or several 'sections' [{value, color?, label?, tooltip?}].

- props: `value`, `sections`, `color`, `size`, `radius`, `striped`, `animated`, `transition_duration`, `orientation` (horizontal/vertical)

### ui.RingProgress

Ring chart of sections [{value, color, tooltip?}] (values add up to at most 100).

- props: `sections`, `label`, `size`, `thickness`, `round_caps`, `root_color`, `transition_duration`, `start_angle`

### ui.SemiCircleProgress

Half-circle gauge for 'value' (0..100).

- props: `value`, `size`, `thickness`, `orientation` (up/down), `fill_direction` (right-to-left/left-to-right), `filled_segment_color`, `empty_segment_color`, `label`, `label_position` (center/bottom), `transition_duration`

### ui.Skeleton

Placeholder block shown while content loads (hidden with visible=False).

- props: `height`, `width`, `circle`, `radius`, `animate`

## forms

### ui.Field

Named field scope inside a Form: the names of the inputs inside are prefixed with this name (nested values, path-keyed errors such as 'company.address.city'). Shows a fieldset with a legend when one is given, and the scope's own error.

- props: `name`, `legend`, `description`, `error`, `variant` (default/filled/unstyled), `gap`

### ui.FieldList

Repeated field groups inside a Form (order lines, contacts): each item is a FieldListItem built by a Python template; the user adds, removes and reorders items (Python applies it, keeping stable item keys) and values submit as a list of objects ('lines.0.sku').

- props: `name`, `label`, `description`, `error`, `add_label`, `min_items`, `max_items`, `addable`, `removable`, `reorderable`, `empty_text`
- events: `on_add`, `on_remove`, `on_move`

### ui.FieldListItem

One item of a FieldList (its key is the component id); holds the item's inputs in a row.

- props: `gap`, `align` (flex-start/center/flex-end/stretch/baseline), `wrap` (wrap/nowrap), `grow`

### ui.Form

Form container. Submitting (a Button type='submit' or Enter in a field) sends a complete snapshot of the named fields' current drafts, also text not committed yet; Python validates (types, required, validators, form validate), commits atomically and calls on_submit with values nested by field path, or returns errors to the fields. Field/FieldList scopes nest names; hidden fields are not submitted.

- props: `disabled`, `error`, `validate_on` (submit/change), `cancelable`, `cancel_label`
- events: `on_submit`, `on_cancel`, `on_reset`

## icons

### ui.Icon

A named icon from the bundled icon set (works offline). Other components take the same names in their icon props; unknown names show a placeholder icon.

- props: `name` (activity/adjustments/alert-circle/alert-triangle/align-center/align-left/align-right/archive/arrow-back-up/arrow-down/arrow-forward-up/arrow-left/arrow-right/arrow-up/arrows-maximize/arrows-sort/battery/bell/bluetooth/bold/bolt/book/bookmark/box/briefcase/brush/bug/building-store/bulb/calendar/camera/chart-bar/chart-line/chart-pie/check/checkbox/chevron-down/chevron-left/chevron-right/chevron-up/chevrons-left/chevrons-right/circle/circle-check/circle-plus/circle-x/clipboard/clipboard-check/clock/cloud/cloud-download/cloud-upload/code/compass/copy/cpu/credit-card/currency-dollar/dashboard/database/device-desktop/device-floppy/device-laptop/device-mobile/dots/dots-vertical/download/edit/external-link/eye/eye-off/file/file-code/file-plus/file-text/filter/flag/flame/folder/folder-open/folder-plus/gift/git-branch/git-commit/git-merge/git-pull-request/grip-horizontal/grip-vertical/heart/heart-filled/help-circle/history/home/hourglass/id-badge/inbox/info-circle/italic/key/language/layout-grid/layout-sidebar/link/list/list-details/loader/lock/lock-open/login/logout/mail/map-pin/maximize/menu/menu-2/message/messages/microphone/minimize/minus/moon/music/news/notes/package/palette/paperclip/pencil/phone/photo/pin/player-pause/player-play/player-record/player-skip-back/player-skip-forward/player-stop/playlist/plug/plus/point/power/printer/question-mark/receipt/refresh/reload/robot/rocket/rotate/scale/school/search/selector/send/server/settings/share/shield/shield-check/shopping-cart/sitemap/sort-ascending/sort-descending/square/stack-2/star/star-filled/sun/table/tag/template/terminal-2/thumb-down/thumb-up/timeline/toggle-left/tool/tools/trash/trophy/truck/typography/underline/unlink/upload/user/user-circle/users/video/volume/volume-off/wallet/wifi/world/x/zoom-in/zoom-out), `size`, `color`, `stroke`

## inputs

### ui.JsonInput

Text area for JSON. `value` is the text; parsing and schema validation belong to Python (use `error`).

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `value`, `format_on_blur`, `validation_error`, `autosize`, `min_rows`, `max_rows`, `indent_spaces`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`

### ui.MaskInput

Text input constrained to a mask (`9` digit, `a` letter, `A` upper-case letter, `*` letter or digit, `#` digit or sign; other characters are literal). `value` is the masked text; `complete` fires with the masked text when every slot is filled.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `value`, `mask`, `slot_char`, `always_show_mask`, `show_mask_on_focus`, `auto_clear`, `separate`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`, `on_enter`, `on_complete`
- slots: `left_section`, `right_section`

### ui.NumberInput

Numeric input with step buttons, formatting and clamping. The value is a finite number, or None when the field is empty.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `value`, `min`, `max`, `step`, `decimal_scale`, `fixed_decimal_scale`, `thousand_separator`, `decimal_separator`, `prefix`, `suffix`, `allow_negative`, `allow_decimal`, `hide_controls`, `clamp_behavior` (strict/blur/none), `start_value`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`, `on_enter`
- slots: `left_section`, `right_section`

### ui.PasswordInput

Password field with a show/hide toggle. The value is kept as a page draft and committed after a pause; never log it.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `read_only`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `value`, `default_visible`, `debounce`, `autocomplete`
- events: `on_change`, `on_blur`, `on_focus`, `on_enter`
- slots: `left_section`

### ui.PhoneInput

International phone number input with country selection. `value` is the raw number text; validate it in Python.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `value`, `default_country`, `preferred_countries`, `only_countries`, `exclude_countries`, `searchable`, `international`, `with_extension`, `with_country_auto_detect`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`, `on_enter`

### ui.PinInput

One-time code input with one box per character. `change` follows the typed text; `complete` fires when every box is filled.

- props: `name`, `value`, `length`, `type` (alphanumeric/number), `mask`, `one_time_code`, `placeholder`, `manage_focus`, `disabled`, `read_only`, `error`, `size`, `radius`, `gap`, `required`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`, `on_complete`

### ui.Rating

Star rating. `value` is the rating (fractions allowed); read_only displays it.

- props: `name`, `value`, `count`, `fractions`, `size`, `color`, `read_only`, `highlight_selected_only`, `allow_clear`
- events: `on_change`

### ui.SearchInput

Search field: a text input with a search icon and a clear button. Escape clears it. Commits after a pause like TextInput.

- props: `value`, `placeholder`, `label`, `description`, `error`, `name`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `clearable`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`, `on_enter`
- slots: `left_section`

### ui.TextInput

Single-line text input. The page owns the draft while typing; the value commits after a pause (debounce) or on blur, and form submissions always use the current draft.

- props: `value`, `label`, `description`, `placeholder`, `error`, `name`, `required`, `disabled`, `read_only`, `size`, `radius`, `max_length`, `autocomplete`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`, `on_enter`
- slots: `left_section`, `right_section`

### ui.Textarea

Multi-line text input; the draft stays in the page while typing and commits after a pause or on blur.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `value`, `autosize`, `min_rows`, `max_rows`, `resize` (none/vertical/both/horizontal), `max_length`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`
- slots: `left_section`, `right_section`

## inputs-advanced

### ui.AlphaSlider

Alpha (opacity) slider over a colour, 0-1. The value commits when the user releases the thumb (or presses an arrow key); `change_end` is delivered right after.

- props: `value`, `color`, `size`
- events: `on_change`, `on_change_end`

### ui.AngleSlider

Circular slider for an angle in degrees (0-360). The value commits when the user releases the thumb (or presses an arrow key); `change_end` is delivered right after.

- props: `name`, `value`, `step`, `with_label`, `marks`, `restrict_to_marks`, `size`, `thumb_size`, `disabled`
- events: `on_change`, `on_change_end`

### ui.ColorInput

Text input with a colour preview and picker popover. `value` is a colour string in `format`.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `value`, `format` (hex/hexa/rgb/rgba/hsl/hsla), `swatches`, `swatches_per_row`, `with_picker`, `with_eye_dropper`, `with_preview`, `fix_on_blur`, `close_on_color_swatch_click`, `disallow_input`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`, `on_enter`

### ui.ColorPicker

Colour picker panel. `value` is a colour string in `format`. The value commits when the user releases the thumb (or presses an arrow key); `change_end` is delivered right after.

- props: `name`, `value`, `format` (hex/hexa/rgb/rgba/hsl/hsla), `swatches`, `swatches_per_row`, `with_picker`, `size`, `full_width`
- events: `on_change`, `on_change_end`

### ui.FileInput

File selection inside the page. The value is a list of {name, size, type} for the chosen files; contents are never sent. Python can only clear it (set value=[]). Native file paths come from the native dialog (app.open_file / Window.pick_files), not from this control.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `value`, `multiple`, `accept`, `clearable`
- events: `on_change`
- slots: `left_section`, `right_section`

### ui.HueSlider

Hue slider (0-360). The value commits when the user releases the thumb (or presses an arrow key); `change_end` is delivered right after.

- props: `value`, `size`
- events: `on_change`, `on_change_end`

### ui.Mentions

Text area with @-style mentions. `value` is the markup text (for example `Hi @[Ada](ada)`); `triggers` list the trigger characters and their suggestions. A `search` event reports queries so Python can replace suggestions.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `value`, `triggers`, `single_line`, `min_rows`, `max_rows`, `nothing_found_message`, `debounce`, `search_debounce`
- events: `on_change`, `on_blur`, `on_focus`, `on_search`

### ui.RangeSlider

Slider for a [low, high] range. The value commits when the user releases the thumb (or presses an arrow key); `change_end` is delivered right after.

- props: `value`, `name`, `min`, `max`, `step`, `precision`, `marks`, `label_always_on`, `show_label_on_hover`, `restrict_to_marks`, `inverted`, `thumb_size`, `orientation` (horizontal/vertical), `disabled`, `size`, `radius`, `color`, `min_range`, `max_range`, `push_on_overlap`
- events: `on_change`, `on_change_end`

### ui.Slider

Slider for one number. The value commits when the user releases the thumb (or presses an arrow key); `change_end` is delivered right after.

- props: `value`, `name`, `min`, `max`, `step`, `precision`, `marks`, `label_always_on`, `show_label_on_hover`, `restrict_to_marks`, `inverted`, `thumb_size`, `orientation` (horizontal/vertical), `disabled`, `size`, `radius`, `color`
- events: `on_change`, `on_change_end`

## inputs-choice

### ui.Autocomplete

Text input with suggestions; the value is free text. `change` follows the typed text (debounced), so it drives server-side suggestions: replace `data` in the handler and set client_filter=False.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `value`, `data`, `client_filter`, `clearable`, `select_first_option_on_change`, `debounce`, `max_dropdown_height`, `limit`
- events: `on_change`, `on_blur`, `on_focus`, `on_enter`
- slots: `left_section`, `right_section`

### ui.Cascader

Pick a path through nested options. `value` is the list of option values from root to leaf, or None.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `data`, `value`, `change_on_select`, `allow_deselect`, `expand_trigger` (click/hover), `searchable`, `clearable`, `nothing_found_message`, `with_columns`, `separator`
- events: `on_change`
- slots: `left_section`, `right_section`

### ui.Checkbox

Checkbox. Standalone it commits `checked`; inside a CheckboxGroup it is a member identified by `value`.

- props: `checked`, `value`, `label`, `description`, `error`, `name`, `required`, `disabled`, `indeterminate`, `size`, `radius`, `color`, `label_position` (left/right)
- events: `on_change`

### ui.CheckboxCard

Card that toggles like a checkbox; standalone it commits `checked`, in a CheckboxGroup it is a member by `value`. Put any content inside.

- props: `checked`, `value`, `with_border`, `radius`, `indeterminate`, `name`
- events: `on_change`

### ui.CheckboxGroup

Group of checkboxes; `value` is the list of checked item values. Commit is atomic per click.

- props: `label`, `description`, `error`, `value`, `name`, `required`, `size`, `with_asterisk`, `max_selected_values`, `read_only`, `disabled`
- events: `on_change`

### ui.CheckboxIndicator

Non-interactive checkbox look (for custom cards and rows).

- props: `checked`, `indeterminate`, `disabled`, `size`, `radius`, `color`

### ui.Chip

Toggle chip. Standalone it commits `checked`; inside a ChipGroup it is a member by `value`.

- props: `checked`, `value`, `label`, `disabled`, `size`, `radius`, `color`, `variant` (outline/light/filled), `type` (radio/checkbox)
- events: `on_change`

### ui.ChipGroup

Group of chips. multiple=True: `value` is a list of values; otherwise one value or None.

- props: `value`, `multiple`
- events: `on_change`

### ui.Combobox

Data-driven dropdown: a button that opens a list with optional search, groups, a footer and a create-option. `value` is the selected option value (or None).

- props: `value`, `data`, `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `variant`, `searchable`, `search_placeholder`, `client_filter`, `clearable`, `creatable`, `create_label`, `nothing_found_message`, `max_dropdown_height`
- events: `on_change`, `on_search`, `on_create`
- slots: `footer`

### ui.MultiSelect

Choose several options. `value` is a list of option values.

- props: `value`, `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `data`, `searchable`, `clearable`, `nothing_found_message`, `client_filter`, `search_debounce`, `with_check_icon`, `check_icon_position` (left/right), `max_dropdown_height`, `limit`, `max_values`, `hide_picked_options`, `with_pills_reorder`
- events: `on_change`, `on_search`
- slots: `left_section`, `right_section`

### ui.NativeSelect

Browser-native select box.

- props: `value`, `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `with_asterisk`, `data`
- events: `on_change`, `on_blur`, `on_focus`
- slots: `left_section`, `right_section`

### ui.Pill

Small pill/tag, optionally removable (`remove` event).

- props: `label`, `with_remove_button`, `size`, `radius`, `disabled`, `variant` (default/contrast)
- events: `on_remove`

### ui.PillGroup

Row of pills.

- props: `size`, `disabled`, `gap`

### ui.PillsInput

Multi-value input shown as removable pills; Enter or comma adds the typed text, Backspace removes the last pill. `data` offers suggestions. Validate values in Python and report with `error`.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `value`, `data`, `max_values`, `allow_duplicates`
- events: `on_change`

### ui.Radio

Radio button. Use inside a RadioGroup (member identified by `value`).

- props: `checked`, `value`, `label`, `description`, `error`, `disabled`, `size`, `radius`, `color`, `label_position` (left/right)
- events: `on_change`

### ui.RadioCard

Card that selects like a radio inside a RadioGroup (member by `value`). Put any content inside.

- props: `value`, `with_border`, `radius`, `name`, `disabled`

### ui.RadioGroup

Group of radios; `value` is the selected item value (or None).

- props: `label`, `description`, `error`, `value`, `name`, `required`, `size`, `with_asterisk`, `read_only`, `disabled`
- events: `on_change`

### ui.RadioIndicator

Non-interactive radio look.

- props: `checked`, `disabled`, `size`, `radius`, `color`

### ui.SegmentedControl

Segmented single choice. The indicator is built in.

- props: `value`, `data`, `name`, `disabled`, `read_only`, `full_width`, `color`, `size`, `radius`, `orientation` (horizontal/vertical), `transition_duration`, `with_items_borders`
- events: `on_change`

### ui.Select

Choose one option from a dropdown. Options may carry a `group`. With client_filter=False, answer `search` events by replacing `data`.

- props: `value`, `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `data`, `searchable`, `clearable`, `nothing_found_message`, `client_filter`, `search_debounce`, `with_check_icon`, `check_icon_position` (left/right), `max_dropdown_height`, `limit`, `allow_deselect`
- events: `on_change`, `on_search`
- slots: `left_section`, `right_section`

### ui.Switch

On/off switch. Standalone it commits `checked`; inside a SwitchGroup it is a member by `value`.

- props: `checked`, `value`, `label`, `description`, `error`, `name`, `required`, `disabled`, `size`, `radius`, `color`, `on_label`, `off_label`, `label_position` (left/right), `with_thumb_indicator`
- events: `on_change`

### ui.SwitchGroup

Group of switches; `value` is the list of enabled item values.

- props: `label`, `description`, `error`, `value`, `name`, `required`, `size`, `with_asterisk`, `max_selected_values`, `read_only`, `disabled`
- events: `on_change`

### ui.TagsInput

Free-form tags with optional suggestions. `value` is the list of tags.

- props: `value`, `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `data`, `max_tags`, `split_chars`, `allow_duplicates`, `clearable`, `accept_value_on_blur`, `client_filter`, `search_debounce`, `max_dropdown_height`, `limit`
- events: `on_change`, `on_search`
- slots: `left_section`, `right_section`

### ui.Toggle

Toggle button; `active` is the on/off state.

- props: `active`, `label`, `name`, `disabled`, `size`, `radius`, `color`, `variant` (light/filled), `auto_width`
- events: `on_change`

### ui.ToolbarToggle

Toggle for toolbars; `active` is the pressed state. Outside a toolbar it renders inside its own.

- props: `active`, `label`, `name`, `disabled`, `auto_width`
- events: `on_change`

### ui.TreeSelect

Select from a tree. mode single: `value` is one option value or None; multiple/checkbox: a list of values.

- props: `label`, `description`, `error`, `placeholder`, `name`, `required`, `disabled`, `size`, `radius`, `variant` (default/filled/unstyled), `with_asterisk`, `read_only`, `data`, `value`, `mode` (single/multiple/checkbox), `check_strictly`, `checked_strategy` (all/parent/child), `default_expand_all`, `expand_on_click`, `searchable`, `clearable`, `max_values`, `with_lines`, `nothing_found_message`
- events: `on_change`
- slots: `left_section`, `right_section`

## layout

### ui.AppShell

Application frame with header, navbar, aside and footer around the main content (children or 'main'). Regions appear when their slot has content.

- props: `header_height`, `navbar_width`, `navbar_breakpoint`, `navbar_collapsed`, `aside_width`, `aside_breakpoint`, `aside_collapsed`, `footer_height`, `padding`, `with_border`, `layout` (default/alt), `mode` (fixed/static)
- slots: `header`, `navbar`, `aside`, `footer`, `main`

### ui.AspectRatio

Keeps its child at a fixed width/height ratio.

- props: `ratio`, `w`, `maw`

### ui.Box

Plain container element with style props. 'component' picks the HTML tag from an allowlist.

- props: `component` (div/section/article/aside/header/footer/main/nav/span/p/ul/ol/li/figure/figcaption/address), `bg`, `c`, `p`, `px`, `py`, `m`, `mx`, `my`, `mt`, `mb`, `ml`, `mr`, `w`, `h`, `maw`, `mah`, `miw`, `mih`, `mod`

### ui.Card

Surface for grouped content; CardSection children can span the full width.

- props: `shadow`, `radius`, `with_border`, `padding`, `orientation` (vertical/horizontal), `w`, `h`

### ui.CardSection

Full-bleed section inside a Card.

- props: `with_border`, `inherit_padding`

### ui.Center

Centers its content horizontally and vertically.

- props: `inline`, `p`, `w`, `h`

### ui.Container

Centers content with a max width.

- props: `size`, `fluid`, `strategy` (block/grid), `p`

### ui.Divider

Horizontal or vertical separator line with optional label.

- props: `label`, `label_position` (left/center/right), `orientation` (horizontal/vertical), `variant` (solid/dashed/dotted), `color`, `size`, `my`, `mx`

### ui.Fieldset

Group of form controls with a legend (disabled disables all controls inside).

- props: `legend`, `variant` (default/filled/unstyled), `disabled`, `radius`

### ui.Flex

Flex container with direction, gap, alignment and wrapping.

- props: `gap`, `row_gap`, `column_gap`, `direction` (row/column/row-reverse/column-reverse), `align` (stretch/center/flex-start/flex-end/baseline), `justify` (center/flex-start/flex-end/space-between/space-around/space-evenly), `wrap` (wrap/nowrap/wrap-reverse), `p`, `w`, `h`

### ui.Grid

12-column grid; put GridColumn children inside.

- props: `gap`, `row_gap`, `column_gap`, `grow`, `justify` (center/flex-start/flex-end/space-between/space-around), `align` (stretch/center/flex-start/flex-end), `columns`, `overflow` (visible/hidden), `type` (media/container)

### ui.GridColumn

A column of a Grid. span/offset/order are numbers or responsive mappings like {"base": 12, "md": 6}.

- props: `span`, `offset`, `order`, `align` (stretch/center/flex-start/flex-end)

### ui.Group

Horizontal flex row of children.

- props: `gap`, `align` (stretch/center/flex-start/flex-end/baseline), `justify` (center/flex-start/flex-end/space-between/space-around), `wrap` (wrap/nowrap), `grow`, `p`

### ui.Paper

Surface with optional shadow, border and radius.

- props: `shadow`, `radius`, `with_border`, `component` (div/section/article/aside/header/footer/main/nav/span/p/ul/ol/li/figure/figcaption/address), `bg`, `p`, `m`, `w`, `h`

### ui.ScrollArea

Scrollable region with styled scrollbars. 'bottom_reached' etc. fire when the edge is reached.

- props: `h`, `mah`, `w`, `type` (auto/always/scroll/hover/never), `scrollbar_size`, `scroll_hide_delay`, `scrollbars` (x/y/xy), `offset_scrollbars`, `overscroll_behavior` (auto/contain/none), `autosize`
- events: `on_bottom_reached`, `on_top_reached`, `on_left_reached`, `on_right_reached`

### ui.Scroller

Horizontally scrolling strip with start/end controls and optional dragging.

- props: `scroll_amount`, `control_size`, `show_start_control`, `show_end_control`, `draggable`, `start_control_icon`, `end_control_icon`

### ui.SimpleGrid

Equal-width grid; 'cols', 'spacing' accept responsive mappings.

- props: `cols`, `spacing`, `vertical_spacing`, `type` (media/container), `min_col_width`, `auto_flow` (auto-fit/auto-fill), `auto_rows`

### ui.Space

Empty spacing element.

- props: `h`, `w`

### ui.SplitPane

Resizable panes (Mantine Splitter). 'sizes' (numbers/percent or px/rem strings) is owned by Python; dragging, arrow keys or double-click reset emit sizes_change with the new sizes.

- props: `sizes`, `orientation` (horizontal/vertical), `with_handle`, `line_size`, `handle_color`, `reset_on_double_click`, `step`, `shift_step`, `redistribute` (nearest/equal), `h`, `w`
- events: `on_sizes_change`

### ui.SplitterPane

One pane of a SplitPane.

- props: `size`, `min`, `max`, `collapsible`, `collapse_threshold`

### ui.Stack

Vertical flex stack of children.

- props: `gap`, `align` (stretch/center/flex-start/flex-end), `justify` (center/flex-start/flex-end/space-between/space-around), `p`

### ui.Toolbar

Keyboard-navigable toolbar (arrow keys move between items).

- props: `orientation` (horizontal/vertical), `loop`, `size`, `radius`, `with_border`, `color`, `variant` (light/filled)

### ui.ToolbarDivider

Separator between toolbar groups.


### ui.ToolbarGroup

Group of related toolbar items.


### ui.ToolbarToggleGroup

Toolbar toggles with single or multiple selection. value is a string (single, or None) or a list (multiple).

- props: `type` (single/multiple), `value`, `disabled`
- events: `on_change`

### ui.ToolbarToggleItem

One choice inside a ToolbarToggleGroup.

- props: `value`, `disabled`, `auto_width`

### ui.VisuallyHidden

Content only read by screen readers.


## misc

### ui.ComboboxPopover

Options popover opened by any target component (slot 'target'): clicking the target toggles a list of options, optionally searchable. value is the selected option value (str | None), or a list of values with multiple=True.

- props: `value`, `data`, `multiple`, `searchable`, `nothing_found_message`, `with_check_icon`, `check_icon_position` (left/right), `allow_deselect`, `max_dropdown_height`, `limit`, `dropdown_width`, `position` (top/top-start/top-end/bottom/bottom-start/bottom-end/left/left-start/left-end/right/right-start/right-end)
- events: `on_change`
- slots: `target`

### ui.FocusTrap

Keeps keyboard focus inside its children while active: Tab and Shift+Tab cycle through the focusable elements inside, and activating it moves focus into it.

- props: `active`

### ui.Input

Bare text input without label (wrap it in InputWrapper for label, description and error). Supports left/right sections and a clear button; the value commits after a pause, on blur or on Enter.

- props: `value`, `placeholder`, `type` (text/email/search/tel/url/password), `variant` (default/filled/unstyled), `size`, `radius`, `error`, `name`, `required`, `disabled`, `read_only`, `pointer`, `max_length`, `autocomplete`, `clearable`, `debounce`
- events: `on_change`, `on_blur`, `on_focus`, `on_enter`
- slots: `left_section`, `right_section`

### ui.InputWrapper

Label, description and error message around its children (typically an Input); the label is linked to an Input placed inside.

- props: `label`, `description`, `error`, `required`, `with_asterisk`, `size`, `label_element` (label/div)

### ui.OverflowList

Row of items (its children) that collapses what does not fit into an overflow indicator: by default a '+N' badge whose popover lists the hidden items. Put your own indicator in the 'overflow' slot.

- props: `max_visible_items`, `max_rows`, `gap`, `collapse_from` (start/end)
- slots: `overflow`

### ui.Portal

Renders its children elsewhere in the page: at the end of the document body, or inside the element whose DOM id or component id is 'target'.

- props: `target`

### ui.ThemeScope

Applies a nested theme (same keys as ui.theme()) to its children only, through scoped CSS variables; the page theme is unchanged. Keys you omit inherit from the page theme.

- props: `theme`

### ui.Transition

Animates its children in and out when 'mounted' changes, with one of Mantine's named transitions.

- props: `mounted`, `transition` (fade/fade-up/fade-down/fade-left/fade-right/scale/scale-y/scale-x/skew-up/skew-down/rotate-left/rotate-right/slide-down/slide-up/slide-left/slide-right/pop/pop-bottom-left/pop-bottom-right/pop-top-left/pop-top-right), `duration`, `exit_duration`, `enter_delay`, `exit_delay`, `timing_function` (ease/ease-in/ease-out/ease-in-out/linear), `keep_mounted`

## navigation

### ui.Breadcrumbs

Trail of children (links or text) joined by a separator.

- props: `separator`, `separator_margin`

### ui.NavLink

Navigation entry; nested NavLinks form a collapsible group. 'opened' (groups) is committed from the page; 'click' fires on activation (mouse or keyboard).

- props: `opened`, `label`, `description`, `active`, `color`, `disabled`, `variant` (light/filled/subtle), `no_wrap`, `children_offset`, `disable_right_section_rotation`, `keep_mounted`
- events: `on_change`, `on_click`
- slots: `left_section`, `right_section`

### ui.Pagination

Page selector (1-based). 'value' is the current page and sends 'change'.

- props: `value`, `total`, `siblings`, `boundaries`, `with_edges`, `with_controls`, `hide_with_one_page`, `disabled`, `size`, `radius`, `color`
- events: `on_change`

### ui.Stepper

Wizard steps. Python owns 'active'; clicking an allowed step sends 'step_click' with its index (set 'active' to move).

- props: `active`, `orientation` (horizontal/vertical), `icon_position` (left/right), `label_position` (right/bottom), `size`, `radius`, `color`, `allow_next_steps_select`, `wrap`, `keep_mounted`
- events: `on_step_click`
- slots: `completed`

### ui.StepperStep

One step of a Stepper; its children are shown while it is the active step.

- props: `label`, `description`, `loading`, `allow_step_select`, `color`
- slots: `icon`, `completed_icon`, `progress_icon`

### ui.TableOfContents

Scroll-spy outline of headings found in the page by a CSS selector.

- props: `variant` (filled/light/none), `color`, `size`, `radius`, `scroll_spy_options`, `initial_data`, `min_depth_to_offset`, `depth_offset`, `auto_contrast`

### ui.Tabs

Tabbed sections. 'value' is the active tab; clicking a tab (or arrow keys) changes it and sends 'change'. Children are one TabsList (with TabsTab buttons) and one TabsPanel per tab.

- props: `value`, `orientation` (horizontal/vertical), `placement` (left/right), `variant` (default/outline/pills), `color`, `radius`, `inverted`, `keep_mounted`, `loop`, `activate_tab_with_keyboard`, `allow_tab_deactivation`
- events: `on_change`

### ui.TabsList

The row of tab buttons inside Tabs.

- props: `grow`, `justify` (flex-start/center/flex-end/space-between)

### ui.TabsPanel

Content of one tab, shown while its value is the active tab.

- props: `value`, `keep_mounted`

### ui.TabsTab

One tab button. 'value' ties it to the TabsPanel with the same value.

- props: `value`, `label`, `color`, `disabled`
- slots: `left_section`, `right_section`

### ui.Tree

Hierarchical data. 'data' is nested {value, label, children?, has_children?}; nodes with has_children and no children load lazily via the 'load_children' event (replace 'data' in the handler). 'selected' commits from the page ('select' event).

- props: `data`, `selected`, `expanded`, `checked`, `multiple`, `check_strictly`, `with_checkboxes`, `expand_on_click`, `select_on_click`, `level_offset`
- events: `on_select`, `on_expand`, `on_load_children`

## overlays

### ui.ActionBar

Bottom bar that slides in with actions (for example when rows are selected). Put buttons and an ActionBarCloseButton inside.

- props: `opened`, `close_on_escape`, `radius`, `z_index`, `with_border`
- events: `on_close`

### ui.ActionBarCloseButton

Close button of an ActionBar (sends the bar's 'close').


### ui.Affix

Content fixed to a window position, e.g. {'bottom': 20, 'right': 20}.

- props: `position`, `z_index`

### ui.Dialog

Small floating dialog fixed to a window corner. Closes through its close button (event 'close').

- props: `opened`, `position`, `with_close_button`, `size`, `radius`, `with_border`, `z_index`
- events: `on_close`

### ui.Drawer

Panel sliding in from a screen edge. 'opened' is owned by Python; Escape, the close button or an outside click request 'close'.

- props: `opened`, `title`, `position` (left/right/top/bottom), `size`, `close_on_escape`, `close_on_click_outside`, `with_close_button`, `with_overlay`, `trap_focus`, `return_focus`, `lock_scroll`, `padding`, `radius`, `z_index`
- events: `on_close`

### ui.HoverCard

Panel shown while the target (slot 'target') is hovered; children are the panel. Events 'open' and 'close' allow lazy loading.

- props: `position` (top/top-start/top-end/bottom/bottom-start/bottom-end/left/left-start/left-end/right/right-start/right-end), `offset`, `with_arrow`, `width`, `shadow`, `radius`, `open_delay`, `close_delay`, `disabled`, `z_index`
- events: `on_open`, `on_close`
- slots: `target`

### ui.LoadingOverlay

Spinner overlay covering its (positioned) parent while 'visible' is true; hide it with visible=False.

- props: `loader_props`, `overlay_props`, `z_index`

### ui.Modal

Dialog over the page. 'opened' is owned by Python; Escape, the close button or an outside click request 'close' which sets opened=False and calls on_close. Focus is trapped while open and returns to the opener.

- props: `opened`, `title`, `size`, `centered`, `full_screen`, `close_on_escape`, `close_on_click_outside`, `with_close_button`, `trap_focus`, `return_focus`, `lock_scroll`, `with_overlay`, `padding`, `radius`, `z_index`
- events: `on_close`

### ui.Overlay

Translucent layer over its parent (blur, colour, gradient); children are centred when 'center' is set.

- props: `background_opacity`, `color`, `blur`, `gradient`, `center`, `fixed`, `radius`, `z_index`

### ui.Popover

Floating panel anchored to a target (slot 'target'); children are the panel. 'opened' is owned by Python and committed when the user toggles it; events 'open'/'close'.

- props: `opened`, `position` (top/top-start/top-end/bottom/bottom-start/bottom-end/left/left-start/left-end/right/right-start/right-end), `offset`, `with_arrow`, `width`, `shadow`, `radius`, `disabled`, `trap_focus`, `return_focus`, `close_on_click_outside`, `close_on_escape`, `keep_mounted`, `z_index`
- events: `on_open`, `on_close`
- slots: `target`

### ui.Tooltip

Label shown when the child element is hovered or focused. 'opened' (optional) forces it open or closed.

- props: `label`, `position` (top/top-start/top-end/bottom/bottom-start/bottom-end/left/left-start/left-end/right/right-start/right-end), `opened`, `with_arrow`, `multiline`, `color`, `radius`, `open_delay`, `close_delay`, `disabled`, `offset`, `w`, `z_index`

### ui.TooltipFloating

Tooltip that follows the cursor over its child.

- props: `label`, `position` (top/top-start/top-end/bottom/bottom-start/bottom-end/left/left-start/left-end/right/right-start/right-end), `multiline`, `color`, `radius`, `disabled`, `offset`, `z_index`

### ui.TooltipGroup

Groups tooltips so that moving between them skips the open delay.

- props: `open_delay`, `close_delay`

## overlays-extra

### ui.FloatingWindow

Draggable window fixed above the page (optionally resizable). Report size changes with 'size_change' ({width, height}).

- props: `initial_position`, `axis` (x/y), `constrain_to_viewport`, `drag_handle_selector`, `resizable`, `dimensions`, `radius`, `shadow`, `with_border`, `z_index`
- events: `on_size_change`

### ui.Menu

Dropdown menu opened from a target (slot 'target'); children are MenuItem and friends. 'opened' is owned by Python (open()/close()); events 'open'/'close'.

- props: `opened`, `position` (top/top-start/top-end/bottom/bottom-start/bottom-end/left/left-start/left-end/right/right-start/right-end), `offset`, `width`, `with_arrow`, `shadow`, `radius`, `trigger` (click/hover/click-hover), `close_on_item_click`, `close_on_escape`, `close_on_click_outside`, `trap_focus`, `return_focus`, `loop`, `disabled`, `z_index`
- events: `on_open`, `on_close`
- slots: `target`

### ui.MenuCheckboxItem

Menu entry with a checkmark; 'checked' is committed from the page.

- props: `checked`, `label`, `color`, `disabled`, `close_menu_on_click`
- events: `on_change`

### ui.MenuContextMenu

Place inside a Menu's 'target' slot: right-click (or long press) on its children opens the menu at the pointer.

- props: `disabled`, `long_press_delay`

### ui.MenuItem

Menu entry (item_type 'item', default), section label ('label') or divider ('divider'). 'click' fires on mouse or Enter.

- props: `label`, `item_type` (item/label/divider), `color`, `disabled`, `close_menu_on_click`
- events: `on_click`
- slots: `left_section`, `right_section`

### ui.MenuRadioGroup

Group of MenuRadioItem entries; 'value' is the selected item and sends 'change'.

- props: `value`
- events: `on_change`

### ui.MenuRadioItem

Radio entry inside a MenuRadioGroup.

- props: `value`, `label`, `color`, `disabled`, `close_menu_on_click`

### ui.MenuSub

Submenu: 'label' is the entry in the parent menu, children (MenuItem...) open beside it.

- props: `label`, `position` (top/top-start/top-end/bottom/bottom-start/bottom-end/left/left-start/left-end/right/right-start/right-end), `open_delay`, `close_delay`, `disabled`, `color`
- slots: `left_section`, `right_section`

### ui.Menubar

Desktop-style menu bar; children are MenubarMenu entries. 'open_change' reports the opened menu index (or None).

- props: `trigger` (click/hover), `loop`, `position` (top/top-start/top-end/bottom/bottom-start/bottom-end/left/left-start/left-end/right/right-start/right-end)
- events: `on_open_change`

### ui.MenubarMenu

One menu of a Menubar: 'label' is its button, children are the menu entries.

- props: `label`, `disabled`

### ui.Tour

Guided tour over the page. Python owns 'opened' and 'step'; the page commits 'step' ('change') and requests 'close'. Children are TourStep entries whose 'target' is a CSS selector in the page.

- props: `opened`, `step`, `mode` (guided/beacon), `with_overlay`, `with_close_button`, `with_keyboard_navigation`, `close_on_escape`, `close_on_overlay_click`, `color`, `spotlight_padding`, `max_width`, `z_index`
- events: `on_change`, `on_close`

### ui.TourStep

One step of a Tour: 'target' (CSS selector, optional) is spotlighted; children are the step text.

- props: `target`, `title`, `position` (top/top-start/top-end/bottom/bottom-start/bottom-end/left/left-start/left-end/right/right-start/right-end/center), `with_overlay`, `spotlight_padding`

## schedule

### ui.AgendaView

Events of a date range (`range_start`..`range_end`) listed by day.

- props: `timezone`, `events`, `range_start`, `range_end`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `date_header_format`, `header_format`, `event_time_format`, `recurrence_expansion_limit`
- events: `on_event_click`

### ui.DayView

One day as a time grid with an all-day row; click/drag on slots, drag to move and resize events (typed events, Python decides).

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `start_time`, `end_time`, `interval_minutes`, `slot_label_format`, `highlight_business_hours`, `business_hours`, `with_current_time_indicator`, `with_current_time_bubble`, `event_drag_interval`, `event_resize_interval`, `with_events_drag_and_drop`, `with_event_resize`, `with_drag_slot_select`, `prevent_event_overlap`, `with_interactive_background_events`, `with_all_day_slot`, `header_format`, `with_agenda`, `event_time_format`, `start_scroll_time`
- events: `on_range_change`, `on_event_click`, `on_event_drop`, `on_event_resize`, `on_slot_click`, `on_day_click`, `on_slot_select`

### ui.MobileMonthView

Compact month for small screens with the selected day's event list; selecting a day commits `selected_date`.

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `selected_date`, `first_day_of_week`, `weekend_days`, `with_weekend_days`, `with_week_numbers`, `with_outside_days`, `highlight_today`, `events_header_format`, `event_time_format`
- events: `on_range_change`, `on_event_click`, `on_day_click`

### ui.MonthView

Month grid with '+N more', drag to move events between days and drag/click days to create.

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `with_events_drag_and_drop`, `with_drag_slot_select`, `prevent_event_overlap`, `with_interactive_background_events`, `first_day_of_week`, `weekend_days`, `with_weekend_days`, `highlight_today`, `weekday_format`, `with_week_numbers`, `with_week_days`, `with_outside_days`, `max_events_per_day`, `with_agenda`, `event_time_format`
- events: `on_range_change`, `on_event_click`, `on_event_drop`, `on_day_click`, `on_slot_select`

### ui.ResourcesDayView

One day with a row per resource; drag events between rooms and times.

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `resources`, `groups`, `group_label_width`, `start_time`, `end_time`, `interval_minutes`, `slot_label_format`, `highlight_business_hours`, `business_hours`, `with_current_time_indicator`, `with_current_time_bubble`, `event_drag_interval`, `event_resize_interval`, `with_events_drag_and_drop`, `with_event_resize`, `with_drag_slot_select`, `prevent_event_overlap`, `with_interactive_background_events`, `slot_width`, `row_height`, `header_format`, `max_events_per_time_slot`
- events: `on_range_change`, `on_event_click`, `on_event_drop`, `on_event_resize`, `on_slot_click`, `on_slot_select`

### ui.ResourcesMonthView

A month with a row per resource; click a day to create, drag to move.

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `resources`, `groups`, `group_label_width`, `with_events_drag_and_drop`, `with_event_resize`, `with_drag_slot_select`, `prevent_event_overlap`, `weekday_format`, `weekend_days`, `with_weekend_days`, `highlight_today`, `day_width`, `row_height`, `max_events_per_time_slot`
- events: `on_range_change`, `on_event_click`, `on_event_drop`, `on_event_resize`, `on_day_click`, `on_slot_select`

### ui.ResourcesSchedule

Resource schedule (rooms, people) switching day/week/month views; events carry `resource_id`, drops between resources report the target resource.

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `resources`, `groups`, `group_label_width`, `view` (day/week/month), `first_day_of_week`, `weekend_days`, `with_events_drag_and_drop`, `with_event_resize`, `with_drag_slot_select`, `prevent_event_overlap`, `with_interactive_background_events`, `start_time`, `end_time`, `interval_minutes`
- events: `on_range_change`, `on_event_click`, `on_event_drop`, `on_event_resize`, `on_slot_click`, `on_day_click`, `on_slot_select`

### ui.ResourcesWeekView

A week with a row per resource, as a time grid or one cell per day (`layout='days'`).

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `resources`, `groups`, `group_label_width`, `start_time`, `end_time`, `interval_minutes`, `slot_label_format`, `highlight_business_hours`, `business_hours`, `with_current_time_indicator`, `with_current_time_bubble`, `event_drag_interval`, `event_resize_interval`, `with_events_drag_and_drop`, `with_event_resize`, `with_drag_slot_select`, `prevent_event_overlap`, `with_interactive_background_events`, `first_day_of_week`, `weekend_days`, `with_weekend_days`, `highlight_today`, `weekday_format`, `layout` (time/days), `day_width`, `slot_width`, `row_height`, `week_label_format`, `max_events_per_time_slot`
- events: `on_range_change`, `on_event_click`, `on_event_drop`, `on_event_resize`, `on_slot_click`, `on_day_click`, `on_slot_select`

### ui.Scheduler

All-in-one schedule (day/week/month/year views, optional agenda) bound to Python events: navigation reports the visible range (`range_change`, bounded loading with `set_provider`), clicks, drag-move, resize and slot selection arrive as typed events that Python accepts or ignores.

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `view` (day/week/month/year), `layout` (default/responsive), `with_agenda`, `event_time_format`, `first_day_of_week`, `weekend_days`, `with_events_drag_and_drop`, `with_event_resize`, `with_drag_slot_select`, `prevent_event_overlap`, `with_interactive_background_events`, `start_time`, `end_time`, `interval_minutes`
- events: `on_range_change`, `on_event_click`, `on_event_drop`, `on_event_resize`, `on_slot_click`, `on_day_click`, `on_slot_select`

### ui.WeekView

Seven-day time grid with all-day row and optional week number.

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `start_time`, `end_time`, `interval_minutes`, `slot_label_format`, `highlight_business_hours`, `business_hours`, `with_current_time_indicator`, `with_current_time_bubble`, `event_drag_interval`, `event_resize_interval`, `with_events_drag_and_drop`, `with_event_resize`, `with_drag_slot_select`, `prevent_event_overlap`, `with_interactive_background_events`, `first_day_of_week`, `weekend_days`, `with_weekend_days`, `highlight_today`, `weekday_format`, `with_all_day_slots`, `with_week_number`, `week_label_format`, `with_agenda`, `event_time_format`, `start_scroll_time`
- events: `on_range_change`, `on_event_click`, `on_event_drop`, `on_event_resize`, `on_slot_click`, `on_day_click`, `on_slot_select`

### ui.YearView

Twelve-month overview marking days with events; clicking a day reports it.

- props: `timezone`, `date`, `events`, `locale` (en/en-gb/cs/sk/de/fr/es/it/pt/pt-br/pl/nl/sv/da/nb/fi/hu/ro/ru/uk/tr/el/ja/ko/zh-cn), `radius`, `mode` (default/static), `with_header`, `recurrence_expansion_limit`, `first_day_of_week`, `weekend_days`, `with_week_numbers`, `with_outside_days`, `with_weekend_days`, `highlight_today`, `month_label_format`
- events: `on_range_change`, `on_day_click`

## streaming

### ui.LogViewer

A rolling log of structured records (time, level, source, message) with level and source filters, text search and a follow switch. Retention is lossy by design and says so: past max_records or max_bytes the oldest records are dropped and the toolbar shows how many. Only the visible rows are in the page; they are fetched from Python as the user scrolls. Use Terminal or StreamingText for output that must not lose anything.

- props: `height`, `max_records`, `max_bytes`, `follow`, `show_time`, `show_source`

### ui.StreamingMarkdown

Markdown that grows while it is produced, such as a chat answer. Same stream rules as StreamingText. While streaming, finished blocks are rendered once and only the unfinished tail is parsed again; after finish() the result is exactly what Markdown shows for the same text, with the same sanitising (no scripts, frames, forms or event handlers; links limited to http(s), mailto and #fragments and opened in the system browser).

- props: `height`, `max_chars`, `typography`, `follow`, `copyable`

### ui.StreamingText

Plain text that grows while it is produced (a model response, a build transcript). Python's append() adds text in order and never drops any: past max_chars nothing is appended, the stream is shown as failed and append() raises StreamLimitError. finish() and fail() end the stream; reset() replaces the text. The page receives only the new text, at most about 30 updates per second, resumes after a reload, and follows new text only while the user is at the bottom.

- props: `height`, `max_chars`, `wrap`, `monospace`, `follow`, `copyable`

## terminal

### ui.Terminal

Terminal emulator (xterm.js, bundled, offline) showing an ordered byte log kept in Python. Output is replayed after a reload from a bounded ring (replay_bytes; older bytes show a visible gap marker) and flows with backpressure: Python's write() reports when the log has no room. Keystrokes reach Python as input events (never when read_only, never logged); attach_session() connects a neutralino.process TerminalSession. Clipboard escape sequences (OSC 52) are ignored, links are not activated, the title and bell have no effect. Constructing a Terminal never starts a process.

- props: `height`, `font_size`, `scrollback`, `read_only`, `cursor_blink`, `theme` (auto/dark/light), `replay_bytes`
- events: `on_input`, `on_resize`, `on_exit`

## typography

### ui.Anchor

A link. Only http, https, mailto and in-page '#' hrefs are used; anything else is rendered as plain text. External links open outside the app window.

- props: `text`, `href`, `underline` (always/hover/not-hover/never), `target` (_blank/_self), `size`, `c`, `truncate`
- events: `on_click`

### ui.Badge

Small label for status or counts; with the click event it acts as a button.

- props: `text`, `variant` (filled/light/outline/dot/transparent/white/default), `size`, `color`, `radius`, `circle`, `full_width`, `component` (div/button)
- events: `on_click`
- slots: `left_section`, `right_section`

### ui.Blockquote

Quotation with optional citation and icon.

- props: `text`, `cite`, `icon`, `icon_size`, `color`, `radius`

### ui.Code

Inline or block monospace text.

- props: `text`, `block`, `color`

### ui.Highlight

Text with highlighted terms: 'highlight' is a string, a list of strings or a list of {term, color}.

- props: `text`, `highlight`, `color`, `whole_word`, `case_insensitive`, `accent_insensitive`

### ui.Kbd

Keyboard key.

- props: `text`, `size`

### ui.List

Ordered or unordered list of ListItem children.

- props: `type` (ordered/unordered), `size`, `spacing`, `center`, `with_padding`, `icon`, `list_style_type`, `start`, `reversed`

### ui.ListItem

An item of a List (text and/or nested components).

- props: `text`, `icon`

### ui.Mark

Marked (highlighted) text.

- props: `text`, `color`

### ui.NumberFormatter

Formats a number for display (prefix, suffix, separators, decimals).

- props: `value`, `prefix`, `suffix`, `decimal_scale`, `fixed_decimal_scale`, `thousand_separator`, `decimal_separator`, `thousands_group_style` (thousand/lakh/wan/none), `allow_negative`

### ui.Table

Static table from data: {head: [...], body: [[...]], foot: [...], caption: str}. For sortable/paged/selectable tables use DataTable.

- props: `data`, `striped`, `highlight_on_hover`, `with_table_border`, `with_column_borders`, `with_row_borders`, `horizontal_spacing`, `vertical_spacing`, `sticky_header`, `sticky_header_offset`, `caption_side` (top/bottom), `layout` (auto/fixed), `tabular_nums`, `scroll_min_width`

### ui.Text

A run of text.

- props: `text`, `size`, `c`, `fw`, `ta` (left/center/right/justify), `truncate`, `line_clamp`, `dimmed`

### ui.Title

Heading h1..h6.

- props: `text`, `order`, `c`, `ta` (left/center/right)

### ui.Typography

Applies readable typographic styles to the components inside it (headings, paragraphs, lists).
