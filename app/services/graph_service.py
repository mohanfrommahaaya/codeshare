"""Graph generation service - AI-driven approach"""
import pandas as pd
import numpy as np
from typing import Dict, Any, List, Optional, Tuple
import logging
import time

logger = logging.getLogger(__name__)

class GraphService:
    """Generates Plotly-compatible graph configurations using AI"""
    
    def __init__(self):
        self.color_schemes = {
            "business": ["#0066CC", "#FF6B35", "#004E89", "#F77F00", "#06A77D"],
        }
    
    def generate_graph(
        self, 
        user_query: str, 
        df: pd.DataFrame, 
        llm_service
    ) -> Optional[Dict[str, Any]]:
        """
        Generate graph using AI to determine chart type and configuration
        
        Args:
            user_query: Natural language query from user
            df: Pandas DataFrame with query results
            llm_service: LLM service instance
            
        Returns:
            Dict with graph configuration or None if error
        """
        start_time = time.time()

        try:
            # Tier 0 — no data
            if df.empty:
                logger.warning("Empty DataFrame — no graph to generate")
                return None

            # Tier 1 — single-row binary opposites → auto donut pie (no LLM call)
            if len(df) == 1:
                opposites = self._try_binary_opposites_chart(df, user_query, start_time)
                if opposites:
                    return opposites
                logger.warning("Single row with only one metric — insufficient for graph")
                return None

            # Limit data for performance
            original_count = len(df)
            if len(df) > 1000:
                logger.info(f"Limiting DataFrame from {len(df)} to 1000 rows")
                df = df.head(1000)

            # Tier 2 — LLM suggests chart type and axes
            logger.info("Requesting chart configuration from AI")
            ai_config = llm_service.suggest_graph_type_and_config(
                user_query=user_query,
                df=df,
                sample_size=5
            )

            if not ai_config or not ai_config.get("chart_type"):
                logger.error("AI did not return valid chart configuration")
                return None

            chart_type = ai_config.get("chart_type", "bar").lower()
            x_axis = ai_config.get("x_axis")
            y_axis = ai_config.get("y_axis")

            logger.info(f"AI selected: {chart_type} (x={x_axis}, y={y_axis})")

            # Tier 3 — heuristic overrides for common LLM misjudgments
            chart_type, x_axis, y_axis = self._apply_chart_heuristics(
                df, chart_type, x_axis, y_axis, user_query
            )

            # Validate chart type
            valid_types = ["bar", "pie", "line", "scatter", "area", "histogram", "box"]
            if chart_type not in valid_types:
                logger.warning(f"Invalid chart type '{chart_type}', defaulting to bar")
                chart_type = "bar"
            
            # Generate Plotly JSON
            plotly_json, config = self._generate_plotly_json(
                df, chart_type, x_axis, y_axis, user_query
            )
            
            # Generate insights
            insights = self._generate_insights(df, chart_type, ai_config)
            
            generation_time = time.time() - start_time
            
            return {
                "graph_type": chart_type,
                "plotly_json": plotly_json,
                "config": config,
                "suggested_insights": insights,
                "row_count": original_count,
                "generation_time": generation_time
            }
            
        except Exception as e:
            logger.error(f"Graph generation error: {e}", exc_info=True)
            return None

    def _try_binary_opposites_chart(
        self, df: pd.DataFrame, query: str, start_time: float
    ) -> Optional[Dict[str, Any]]:
        """Tier 1: auto donut pie for single-row results with exactly two
        numeric columns (e.g. {ClosedCases: 396, OpenCases: 604})."""
        numeric_cols = df.select_dtypes(include=['number']).columns.tolist()
        if len(numeric_cols) != 2:
            return None
        col1, col2 = numeric_cols[0], numeric_cols[1]
        logger.info(f"Single-row binary chart: {col1}={df[col1].iloc[0]}, {col2}={df[col2].iloc[0]}")
        chart_df = pd.DataFrame({col1: [df[col1].iloc[0]], col2: [df[col2].iloc[0]]})
        melted = chart_df.melt(var_name='Category', value_name='Count')
        plotly_json, config = self._create_pie_chart(melted, 'Category', 'Count', query)
        return {
            "graph_type": "pie",
            "plotly_json": plotly_json,
            "config": config,
            "suggested_insights": [],
            "row_count": 1,
            "generation_time": time.time() - start_time,
        }

    @staticmethod
    def _is_date_column(series: pd.Series) -> bool:
        if pd.api.types.is_datetime64_any_dtype(series):
            return True
        name = str(series.name).lower()
        return any(kw in name for kw in ('date', 'time', 'year', 'month', 'day'))

    def _apply_chart_heuristics(
        self, df: pd.DataFrame, chart_type: str,
        x_axis: str, y_axis: str, query: str,
    ) -> Tuple[str, str, str]:
        """Tier 3: correct common LLM chart-type misjudgments based on data shape."""
        if x_axis is None or x_axis not in df.columns:
            return chart_type, x_axis, y_axis

        x_series = df[x_axis]
        x_unique = x_series.nunique()

        # Pie with > 10 categories → bar (pie gets unreadable)
        if chart_type == "pie" and x_unique > 10:
            logger.info(f"Heuristic: pie → bar ({x_unique} unique values in '{x_axis}')")
            return "bar", x_axis, y_axis

        # Date-like x-axis + bar → line / area (trend over time)
        if chart_type == "bar" and self._is_date_column(x_series):
            logger.info(f"Heuristic: bar → line (date column '{x_axis}' detected)")
            return "line", x_axis, y_axis

        # Binary categories (2 unique) + bar → pie (binary comparisons are pie-friendly)
        if chart_type == "bar" and x_unique == 2 and not self._is_date_column(x_series):
            logger.info(f"Heuristic: bar → pie ({x_unique} unique values in '{x_axis}')")
            return "pie", x_axis, y_axis

        # Scatter with non-numeric x or y → bar (scatter needs two numerics)
        if chart_type == "scatter":
            if x_axis not in df.columns or not pd.api.types.is_numeric_dtype(df[x_axis]):
                logger.info(f"Heuristic: scatter → bar (non-numeric x-axis '{x_axis}')")
                return "bar", x_axis, y_axis
            if y_axis and y_axis in df.columns and not pd.api.types.is_numeric_dtype(df[y_axis]):
                logger.info(f"Heuristic: scatter → bar (non-numeric y-axis '{y_axis}')")
                return "bar", x_axis, y_axis

        # Line chart with non-date categorical x → bar (line implies trend/sequence)
        if chart_type == "line" and not self._is_date_column(x_series) and x_unique > 2:
            logger.info(f"Heuristic: line → bar (non-date categorical x-axis '{x_axis}')")
            return "bar", x_axis, y_axis

        return chart_type, x_axis, y_axis

    def _generate_plotly_json(
        self, 
        df: pd.DataFrame, 
        chart_type: str,
        x_axis: str,
        y_axis: str,
        query: str
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Generate Plotly JSON based on chart type"""
        
        # Validate columns
        if x_axis not in df.columns:
            logger.warning(f"X-axis '{x_axis}' not found, using first column")
            x_axis = df.columns[0]
        
        if y_axis and y_axis not in df.columns:
            logger.warning(f"Y-axis '{y_axis}' not found, using second column")
            y_axis = df.columns[1] if len(df.columns) > 1 else df.columns[0]
        
        # Route to chart generator
        generators = {
            "bar": self._create_bar_chart,
            "pie": self._create_pie_chart,
            "line": self._create_line_chart,
            "scatter": self._create_scatter_chart,
            "area": self._create_area_chart,
            "histogram": self._create_histogram_chart,
            "box": self._create_box_chart,
        }
        
        generator = generators.get(chart_type, self._create_bar_chart)
        return generator(df, x_axis, y_axis, query)
    
    def _create_bar_chart(self, df: pd.DataFrame, x_col: str, y_col: str, query: str) -> Tuple[Dict, Dict]:
        """Create bar chart"""
        df_clean = df.copy()
        df_clean[x_col] = df_clean[x_col].fillna('Unspecified')
        
        # Sort and limit to top 20
        df_sorted = df_clean.sort_values(y_col, ascending=False).head(20)
        
        plotly_json = {
            "data": [{
                "type": "bar",
                "x": df_sorted[x_col].astype(str).tolist(),
                "y": df_sorted[y_col].tolist(),
                "marker": {"color": self.color_schemes["business"][0]},
                "text": df_sorted[y_col].tolist(),
                "textposition": "auto"
            }],
            "layout": {
                "title": {"text": query[:100], "font": {"size": 18}},
                "xaxis": {"title": str(x_col)},
                "yaxis": {"title": str(y_col)},
                "template": "plotly_white",
                "hovermode": "closest"
            }
        }
        
        config = {
            "x_axis": str(x_col),
            "y_axis": str(y_col),
            "aggregation": "sum",
            "orientation": "v",
            "color_scheme": "business"
        }
        
        return plotly_json, config
    
    def _create_pie_chart(self, df: pd.DataFrame, x_col: str, y_col: str, query: str) -> Tuple[Dict, Dict]:
        """Create pie chart"""
        df_clean = df.copy()
        df_clean[x_col] = df_clean[x_col].fillna('Unspecified')
        
        # Aggregate by category
        df_agg = df_clean.groupby(x_col)[y_col].sum().reset_index()
        df_agg = df_agg.sort_values(y_col, ascending=False)
        
        # Limit to top 8 slices
        if len(df_agg) > 8:
            top_7 = df_agg.head(7)
            others_sum = df_agg.iloc[7:][y_col].sum()
            labels = top_7[x_col].astype(str).tolist() + ['Others']
            values = top_7[y_col].tolist() + [others_sum]
        else:
            labels = df_agg[x_col].astype(str).tolist()
            values = df_agg[y_col].tolist()
        
        plotly_json = {
            "data": [{
                "type": "pie",
                "labels": labels,
                "values": values,
                "marker": {"colors": self.color_schemes["business"]},
                "textinfo": "label+percent",
                "hole": 0.3
            }],
            "layout": {
                "title": {"text": query[:100], "font": {"size": 18}},
                "template": "plotly_white",
                "showlegend": True
            }
        }
        
        config = {
            "x_axis": str(x_col),
            "y_axis": str(y_col),
            "aggregation": "sum",
            "color_scheme": "business"
        }
        
        return plotly_json, config
    
    def _create_line_chart(self, df: pd.DataFrame, x_col: str, y_col: str, query: str) -> Tuple[Dict, Dict]:
        """Create line chart"""
        df_sorted = df.sort_values(x_col)
        
        plotly_json = {
            "data": [{
                "type": "scatter",
                "mode": "lines+markers",
                "x": df_sorted[x_col].astype(str).tolist(),
                "y": df_sorted[y_col].tolist(),
                "line": {"color": self.color_schemes["business"][0], "width": 3},
                "marker": {"size": 8}
            }],
            "layout": {
                "title": {"text": query[:100], "font": {"size": 18}},
                "xaxis": {"title": str(x_col)},
                "yaxis": {"title": str(y_col)},
                "template": "plotly_white"
            }
        }
        
        config = {
            "x_axis": str(x_col),
            "y_axis": str(y_col),
            "aggregation": "none",
            "color_scheme": "business"
        }
        
        return plotly_json, config
    
    def _create_scatter_chart(self, df: pd.DataFrame, x_col: str, y_col: str, query: str) -> Tuple[Dict, Dict]:
        """Create scatter plot"""
        plotly_json = {
            "data": [{
                "type": "scatter",
                "mode": "markers",
                "x": df[x_col].tolist(),
                "y": df[y_col].tolist(),
                "marker": {"size": 10, "color": self.color_schemes["business"][0], "opacity": 0.7}
            }],
            "layout": {
                "title": {"text": query[:100], "font": {"size": 18}},
                "xaxis": {"title": str(x_col)},
                "yaxis": {"title": str(y_col)},
                "template": "plotly_white"
            }
        }
        
        config = {
            "x_axis": str(x_col),
            "y_axis": str(y_col),
            "color_scheme": "business"
        }
        
        return plotly_json, config
    
    def _create_area_chart(self, df: pd.DataFrame, x_col: str, y_col: str, query: str) -> Tuple[Dict, Dict]:
        """Create area chart"""
        plotly_json, config = self._create_line_chart(df, x_col, y_col, query)
        plotly_json["data"][0]["fill"] = "tozeroy"
        return plotly_json, config
    
    def _create_histogram_chart(self, df: pd.DataFrame, x_col: str, y_col: str, query: str) -> Tuple[Dict, Dict]:
        """Create histogram"""
        plotly_json = {
            "data": [{
                "type": "histogram",
                "x": df[x_col].tolist(),
                "marker": {"color": self.color_schemes["business"][0]},
                "nbinsx": 30
            }],
            "layout": {
                "title": {"text": f"Distribution of {x_col}", "font": {"size": 18}},
                "xaxis": {"title": str(x_col)},
                "yaxis": {"title": "Frequency"},
                "template": "plotly_white"
            }
        }
        
        config = {
            "x_axis": str(x_col),
            "y_axis": "frequency",
            "color_scheme": "business"
        }
        
        return plotly_json, config
    
    def _create_box_chart(self, df: pd.DataFrame, x_col: str, y_col: str, query: str) -> Tuple[Dict, Dict]:
        """Create box plot"""
        plotly_json = {
            "data": [{
                "type": "box",
                "y": df[y_col].tolist(),
                "marker": {"color": self.color_schemes["business"][0]}
            }],
            "layout": {
                "title": {"text": f"Distribution of {y_col}", "font": {"size": 18}},
                "yaxis": {"title": str(y_col)},
                "template": "plotly_white"
            }
        }
        
        config = {
            "y_axis": str(y_col),
            "color_scheme": "business"
        }
        
        return plotly_json, config
    
    def _generate_insights(
        self, 
        df: pd.DataFrame, 
        chart_type: str,
        ai_config: Dict
    ) -> List[Dict[str, Any]]:
        """Generate statistical insights"""
        insights = []
        
        try:
            y_col = ai_config.get("y_axis")
            x_col = ai_config.get("x_axis")
            
            # Data volume
            insights.append({
                "type": "distribution",
                "severity": "info",
                "message": f"Analyzed {len(df):,} data points across {len(df.columns)} columns",
                "icon": "database",
                "value": float(len(df))
            })
            
            # Peak value
            if y_col and y_col in df.columns and pd.api.types.is_numeric_dtype(df[y_col]):
                max_val = df[y_col].max()
                max_idx = df[y_col].idxmax()
                
                if x_col and x_col in df.columns:
                    top_category = df.loc[max_idx, x_col]
                    if pd.notna(top_category):
                        insights.append({
                            "type": "peak",
                            "severity": "success",
                            "message": f"Highest value: {top_category} with {max_val:,.0f}",
                            "icon": "star",
                            "value": float(max_val)
                        })
                
                # Percentage of total
                if chart_type in ["bar", "pie"]:
                    total = df[y_col].sum()
                    if total > 0:
                        percentage = (max_val / total) * 100
                        if percentage > 50:
                            insights.append({
                                "type": "comparison",
                                "severity": "info",
                                "message": f"Top item represents {percentage:.1f}% of total",
                                "icon": "pie-chart",
                                "value": float(percentage)
                            })
            
            # AI reasoning
            if ai_config.get("reasoning"):
                insights.append({
                    "type": "comparison",
                    "severity": "info",
                    "message": ai_config["reasoning"],
                    "icon": "lightbulb",
                    "value": 0
                })
        
        except Exception as e:
            logger.error(f"Insight generation error: {e}")
        
        return insights[:5]