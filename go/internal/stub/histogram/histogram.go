// Package histogram replaces github.com/prometheus/prometheus/model/histogram.
// The float codecs do not use histograms; the types exist only so that the
// interface signatures copied from Prometheus compile.
package histogram

type Histogram struct{}
type FloatHistogram struct{}
