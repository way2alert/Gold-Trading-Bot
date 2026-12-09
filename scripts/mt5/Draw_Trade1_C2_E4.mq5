//+------------------------------------------------------------------+
//|                                            Draw_Trade1_C2_E4.mq5 |
//|     Draws Trade #1 (2026-01-05) Entry, Initial SL, 1R BE, Peak,  |
//|     Trailing SL Steps, TP Ceiling & Exit directly on MT5 Chart   |
//+------------------------------------------------------------------+
#property copyright "XAUUSD AI Trader v2.1"
#property version   "1.00"
#property script_show_inputs false

void DrawHLine(const string name, double price, color clr, ENUM_LINE_STYLE style, int width, const string desc)
{
   ObjectDelete(0, name);
   ObjectCreate(0, name, OBJ_HLINE, 0, 0, price);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_STYLE, style);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, width);
   ObjectSetString(0, name, OBJPROP_TEXT, desc);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, true);
}

void DrawVLine(const string name, datetime t, color clr, ENUM_LINE_STYLE style, const string desc)
{
   ObjectDelete(0, name);
   ObjectCreate(0, name, OBJ_VLINE, 0, t, 0);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_STYLE, style);
   ObjectSetString(0, name, OBJPROP_TEXT, desc);
}

void DrawSeg(const string name, datetime t1, double p1, datetime t2, double p2, color clr, int width)
{
   ObjectDelete(0, name);
   ObjectCreate(0, name, OBJ_TREND, 0, t1, p1, t2, p2);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, width);
   ObjectSetInteger(0, name, OBJPROP_RAY_RIGHT, false);
}

void DrawTextLabel(const string name, datetime t, double price, color clr, const string txt)
{
   ObjectDelete(0, name);
   ObjectCreate(0, name, OBJ_TEXT, 0, t, price);
   ObjectSetString(0, name, OBJPROP_TEXT, txt);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, 9);
}

void OnStart()
{
   datetime tSignal   = D'2026.01.05 17:59';
   datetime tEntry    = D'2026.01.05 18:00';
   datetime tBE       = D'2026.01.06 16:52';
   datetime tTrail1   = D'2026.01.06 22:58';
   datetime tPeak     = D'2026.01.07 01:27';
   datetime tExit     = D'2026.01.07 07:34';

   double donchian20  = 4442.57;
   double entryPx     = 4448.98;
   double initSL      = 4411.56;
   double beSL        = 4448.98;
   double trailSL     = 4454.47;
   double peakPx      = 4500.35;
   double exitPx      = 4454.42;
   double tpCeiling   = 4815.34;

   // Horizontal reference lines
   DrawHLine("T1_DONCHIAN20", donchian20, clrSilver, STYLE_DOT, 1, "Donchian20 High 4442.57");
   DrawHLine("T1_ENTRY_PX",   entryPx,    clrDodgerBlue, STYLE_DASH, 1, "BUY 0.01 @ 4448.98 (Ask)");
   DrawHLine("T1_INIT_SL",    initSL,     clrRed, STYLE_DASH, 1, "Initial SL 4411.56");
   DrawHLine("T1_TRAIL_SL",   trailSL,    clrLime, STYLE_DOT, 1, "Final Trail SL 4454.47");
   DrawHLine("T1_TP_CEIL",    tpCeiling,  clrGold, STYLE_DOT, 1, "TP Ceiling 4815.34 (20x ATR)");

   // Vertical event markers (MT5 Server Time)
   DrawVLine("T1_SIG_V",   tSignal, clrOrange, STYLE_DOT, "H1 Signal 17:59");
   DrawVLine("T1_ENTRY_V", tEntry,  clrDodgerBlue, STYLE_SOLID, "Entry M1 18:00");
   DrawVLine("T1_BE_V",    tBE,     clrAqua, STYLE_DOT, "1R BE 16:52");
   DrawVLine("T1_EXIT_V",  tExit,   clrLime, STYLE_SOLID, "Exit M1 07:34 (+$5.39)");

   // Entry and Exit arrows
   ObjectDelete(0, "T1_ARROW_BUY");
   ObjectCreate(0, "T1_ARROW_BUY", OBJ_ARROW_BUY, 0, tEntry, entryPx);
   ObjectSetInteger(0, "T1_ARROW_BUY", OBJPROP_COLOR, clrDodgerBlue);
   ObjectSetInteger(0, "T1_ARROW_BUY", OBJPROP_WIDTH, 3);

   ObjectDelete(0, "T1_ARROW_EXIT");
   ObjectCreate(0, "T1_ARROW_EXIT", OBJ_ARROW_SELL, 0, tExit, exitPx);
   ObjectSetInteger(0, "T1_ARROW_EXIT", OBJPROP_COLOR, clrLime);
   ObjectSetInteger(0, "T1_ARROW_EXIT", OBJPROP_WIDTH, 3);

   // Trailing SL Staircase path
   DrawSeg("T1_SL_STEP1", tEntry,  initSL,  tBE,     initSL,  clrRed, 2);
   DrawSeg("T1_SL_STEP2", tBE,     initSL,  tBE,     beSL,    clrOrange, 2);
   DrawSeg("T1_SL_STEP3", tBE,     beSL,    tTrail1, beSL,    clrOrange, 2);
   DrawSeg("T1_SL_STEP4", tTrail1, beSL,    tPeak,   trailSL, clrGold, 2);
   DrawSeg("T1_SL_STEP5", tPeak,   trailSL, tExit,   trailSL, clrLime, 2);

   // Labels directly visible on chart
   DrawTextLabel("T1_LBL_ENT",  tEntry, entryPx - 2.0, clrDodgerBlue, "BUY 0.01 @ 4448.98");
   DrawTextLabel("T1_LBL_PEAK", tPeak,  peakPx + 3.0,  clrGold,       "Peak 4500.35");
   DrawTextLabel("T1_LBL_EXIT", tExit,  exitPx - 3.0,  clrLime,       "Exit 4454.42 (+$5.39)");

   // Navigate chart cleanly only if Entry candle exists in local MT5 history
   int shift = iBarShift(_Symbol, _Period, tEntry, true);
   if(shift < 0)
      shift = iBarShift(_Symbol, PERIOD_H1, tEntry, true);
   datetime oldestBar = iTime(_Symbol, _Period, Bars(_Symbol, _Period) - 1);
   if(iBarShift(_Symbol, _Period, tEntry, true) >= 0)
   {
      ChartSetInteger(0, CHART_AUTOSCROLL, false);
      ChartNavigate(0, CHART_END, -(shift > 20 ? shift - 20 : 0));
      Print("Trade #1 drawn cleanly! Entry bar shift = ", shift);
   }
   else
   {
      Print("Trade #1 objects drawn, but ", EnumToString(_Period), " history only goes back to ", TimeToString(oldestBar), ". Switch chart to H1/H4 or increase Max bars in chart.");
   }
   ChartRedraw(0);
}
