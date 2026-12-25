# Room Thermal Compare (experimental)

Compare how fast each room loses heat, warms from the sun for free, and responds to heating, relative to the other rooms and to outdoors. No assumed COP.

## Credit
Built on the idea of **[Home Performance](https://github.com/Hugofromfrance/home_performance)** by Hugo (@Hugofromfrance), MIT licensed. This is a separate integration with a different calculation; the original is credited in `LICENSE`. Full description of the calculation: [docs/METHOD.md](docs/METHOD.md).

## HACS
HACS → ⋮ → Custom repositories → add this repository URL, category *Integration*. Or copy `custom_components/room_thermal` manually.

---
(בעברית)

אינטגרציה חדשה ל-Home Assistant, נפרדת מ-Home Performance (שיכולה להישאר מותקנת). נגזרת ברעיון שלה (MIT, Hugofromfrance), אבל בלי הנחת COP. תיעוד מלא: docs/METHOD.md.

## מה היא מחשבת
לכל חדר, לפי ממוצעים שעתיים מהיסטוריית ה-Recorder (עד 14 יום, מתעדכן כל שעה):

    dT/dt = a·(חוץ − T) + b·(חדרים אחרים − T) + c·(קירות − T) + s·שמש·עננות + p·הספק_חשמלי

- **a** איבוד לחוץ (מדד הבידוד והדירוג), **b** חילוף חום עם חדרים אחרים, **c** אגירה איטית בקירות (נכנסת רק אם משפרת בבדיקה על נתונים שלא שימשו להתאמה).
- איבוד נמדד **רק בלילה עמוק** (חשוך וגם 4 שעות לפני כן, בלי חימום), כדי שהשמש והחום שנאגר ממנה לא ישבשו.
- **s** התחממות טבעית מהשמש, מחושבת מהיום אחרי שהאיבוד ידוע. אפשר לבחור ישות מזג אוויר כדי להתחשב בעננות.
- **p** תגובה לחימום, ולכן **W לכל מעלה = (a+b)/p** בלי הנחת COP. בחירת ישות מזגן מבחינה בין קירור לחימום.
- לכל תוצאה יש טווח (bootstrap על ימים שלמים). טווח רחב מדי = ביטחון נמוך וללא דירוג.
- תיעוד מלא של השיטה והמגבלות: docs/METHOD.md

## התקנה
1. העתק `custom_components/room_thermal` ל-`/config/custom_components/`, הפעל מחדש את HA.
2. הגדרות → מכשירים ושירותים → הוסף אינטגרציה → Room Thermal Compare.
3. בחר חיישן טמפרטורה חיצוני, ואז הוסף חדרים (לפחות 2): שם, חיישן טמפרטורה, ואופציונלית חיישן הספק (W) **או מונה אנרגיה (kWh)** של המזגן. חדר בלי חיישן הספק נחשב לא מחומם.

## Sensor correction

Internal AC sensors often read higher than a room sensor placed lower down. Each room has an optional correction in °C that is added to its readings (for example `-1.5`). Set it when adding the room, or later under Configure > "Correct a room's temperature sensor". A constant value is an approximation: the difference usually grows while the AC is heating. Add each physical room once, even if it has two sensors.

## Central heating or cooling

If one system serves the whole house, choose its power sensor, energy counter or switch under Configure > "Set the central heating/cooling system". Hours when it runs, and 2 hours after, are left out of the comparison, because the heat it gives each room is not measured. If you choose several entities, an hour is skipped only when all of them are active; this helps when the power sensor also sees other loads.

## מגבלות
- חיישן ברזולוציה גסה או שמושפע מהמזגן עצמו נותן ביטחון נמוך. חיישן חוץ בשמש מעוות את גורם השמש.
- ה-Recorder שומר בדרך כלל פחות מ-14 יום; שעות בלי נתוני עננות או מצב מזגן מוחרגות.
- אי אפשר לקבל ערך בידוד אמיתי (W/K) בלי לדעת כמה חום נכנס; דירוג בין חדרים כן אפשרי.
- לא נבדק מול מדידת בידוד מקצועית. הבדיקות ב-tests/ הן סימולציה.
