"""GPU motion interpolation for Witness. No frame downloads or CPU motion search."""
import moderngl as gpu

# RG = old -> new. BA = new -> old. Each texel describes an overlapping
# block centred every four source pixels. Work in source pixel units.
SEARCH = """
#version 330
uniform sampler2D a, b;
out vec4 result;

float cost(sampler2D src, sampler2D dst, vec2 p, vec2 v, vec2 stepUV) {
    float err = 0.;
    for(int y=-2; y<=2; y++) for(int x=-2; x<=2; x++){
        vec2 q = p + vec2(x,y)*3.*stepUV;
        vec3 delta = abs(textureLod(src,q,0.).rgb-textureLod(dst,q+v*stepUV,0.).rgb);
        err += dot(delta, vec3(.299,.587,.114));
    }
    return err/25. + length(v)*.00045;
}

vec2 matchBlock(sampler2D src, sampler2D dst, vec2 p, vec2 scale) {
    vec2 best = vec2(0.);
    float score = cost(src,dst,p,best,scale);
    if(score < .009) return best;
    // The coarse grid can skip thin vertical lines during horizontal
    // scrolling. Check exact pixel shifts on the two camera axes first.
    for(int i=1;i<=32;i++){
        for(int j=0;j<4;j++){
            vec2 v=float(i)*(j<2 ? vec2(j==0?-1:1,0) : vec2(0,j==2?-1:1));
            vec2 end=p+v*scale;
            if(any(lessThan(end,vec2(0.))) || any(greaterThan(end,vec2(1.)))) continue;
            float error=cost(src,dst,p,v,scale);
            if(error<score){score=error; best=v;}
        }
        if(score<float(i)*.00045+.004) return best;
    }
    // Search diagonals independently of the best axis-aligned candidate.
    for(int pass=0;pass<3;pass++){
        vec2 origin = pass==0 ? vec2(0.) : best;
        int radius = pass==0 ? 6 : 2;
        float stride = pass==0 ? 4. : (pass==1 ? 2. : 1.);
        for(int y=-radius;y<=radius;y++) for(int x=-radius;x<=radius;x++){
            vec2 v=origin+vec2(x,y)*stride;
            vec2 end=p+v*scale;
            if(any(lessThan(end,vec2(0.))) || any(greaterThan(end,vec2(1.)))) continue;
            float error=cost(src,dst,p,v,scale);
            if(error < score){score=error; best=v;}
        }
    }
    return score < .12 ? best : vec2(0.);
}

void main(){
    vec2 stepUV=1./vec2(textureSize(a,0));
    vec2 p=gl_FragCoord.xy*4.*stepUV;
    result=vec4(matchBlock(a,b,p,stepUV),matchBlock(b,a,p,stepUV));
}
"""

# Vote across nearby blocks in both directions. A wide, shallow window
# follows camera pans whose speed varies with depth down the screen.
CONSENSUS = """
#version 330
uniform sampler2D field;
out vec4 result;
void main(){
    ivec2 p=ivec2(gl_FragCoord.xy), limit=textureSize(field,0)-1;
    vec2 v=vec2(0.);
    int count=0, votes=0;
    for(int pass=0;pass<2;pass++){
        for(int y=-1;y<=1;y++) for(int x=-4;x<=4;x++){
            ivec2 q=p+ivec2(x,y);
            if(any(lessThan(q,ivec2(0))) || any(greaterThan(q,limit))) continue;
            vec4 pair=texelFetch(field,q,0);
            for(int i=0;i<2;i++){
                vec2 m=i==0 ? pair.xy : -pair.zw;
                if(pass==0){
                    if(count==0) v=m;
                    count+=all(equal(v,m)) ? 1 : -1;
                }else{
                    if(all(equal(v,m))) votes++;
                    count++;
                }
            }
        }
        if(pass==0) count=0;
    }
    result=vec4(v,float(votes)/float(count),1.);
}
"""

# Measure a shared horizontal camera shift across the width of the scene.
# Overlapping rows accommodate perspective without each tile choosing its
# own direction. Recompute from this pair only, even on a rapid reversal.
SCROLL = """
#version 330
uniform sampler2D field;
out vec4 result;
void main(){
    float bins[65];
    for(int i=0;i<65;i++) bins[i]=0.;
    int row=int(gl_FragCoord.y);
    ivec2 size=textureSize(field,0);
    float total=0.,moving=0.;
    for(int y=max(0,row-4);y<=min(size.y-1,row+4);y++){
        float weight=float(5-abs(row-y));
        for(int x=1;x<size.x;x+=3){
            vec4 pair=texelFetch(field,ivec2(x,y),0);
            for(int j=0;j<2;j++){
                vec2 v=j==0 ? pair.xy : -pair.zw;
                total+=weight;
                if(dot(v,v)<.5) continue;
                moving+=weight;
                if(v.y==0. && abs(v.x)<=32.) bins[32+int(v.x)]+=weight;
            }
        }
    }
    int k=32;
    for(int i=0;i<65;i++) if(bins[i]>bins[k]) k=i;
    float support=bins[k]/max(total,1.);
    float agreement=bins[k]/max(moving,1.);
    result=vec4(float(k-32),support,agreement,1.);
}
"""

# Resolve crossing motion and uncovered pixels at native resolution.
# FBO row zero is the first uploaded RGB row, including for the motion map.
WARP = """
#version 330
uniform sampler2D a, b, flow, consensus, scroll;
uniform float t;
out vec4 result;
vec2 p, stepUV;
float best;
vec3 value;

// A single matching colour is ambiguous on tile maps and repeating sprites.
float patchError(vec2 q, vec2 r){
    float err=0.;
    for(int i=0;i<4;i++){
        vec2 d=(i<2 ? vec2(i==0?-2:2,0) : vec2(0,i==2?-2:2))*stepUV;
        err+=length(textureLod(a,q+d,0.).rgb-textureLod(b,r+d,0.).rgb);
    }
    return err*.25;
}

void candidate(vec2 v) {
    if(dot(v,v)<.25) return;
    vec2 q=p-t*v*stepUV, r=p+(1.-t)*v*stepUV;
    bool oldOnly=any(lessThan(r,vec2(0.))) || any(greaterThan(r,vec2(1.)));
    bool newOnly=any(lessThan(q,vec2(0.))) || any(greaterThan(q,vec2(1.)));
    vec3 first=textureLod(a,q,0.).rgb, last=textureLod(b,r,0.).rgb;
    // A reliable match points back at its origin in the opposite field.
    float f=length(textureLod(flow,q,0.).xy-v);
    float g=length(textureLod(flow,r,0.).zw+v);
    if(oldOnly || newOnly){
        // At the edge of a pan only one frame contains the revealed strip.
        // Require the same scroll vector further inside the screen.
        vec2 inner=p+(newOnly ? 1. : -1.)*normalize(v)*max(16.,length(v)+6.)*stepUV;
        vec4 support=textureLod(flow,inner,0.);
        if(best>.04 && length(support.xy-v)<1. && length(support.zw+v)<1.){
            value=newOnly ? last : first;
            best=.04;
        }
        return;
    }
    float score=length(first-last);
    if(f+g>2.5){
        // A block straddling the edge of a stationary overlay can lose
        // its match. Only accept an almost exact patch with local support.
        if(score>.025 || min(f,g)>1. || patchError(q,r)>.035) return;
        score+=.02;
    }else{
        score+=.025*(f+g);
    }
    if(score>=best) return;
    score+=.55*patchError(q,r);
    if(score < best) {
        best=score;
        value=mix(first,last,t);
    }
}

void main(){
    stepUV=1./vec2(textureSize(a,0));
    p=gl_FragCoord.xy*stepUV;
    vec3 first=texture(a,p).rgb, last=texture(b,p).rgb;
    // Hold the nearer real image at occlusions, cuts and unreliable matches.
    value=t<.5 ? first : last;
    float stationary=length(first-last)+.55*patchError(p,p);
    // At the boundary of an overlay one side of the patch can move.
    // Keep the real pixel if a textured neighbour also stayed put.
    if(length(first-last)<.014){
        for(int i=0;i<4;i++){
            vec2 d=(i<2 ? vec2(i==0?-1:1,0) : vec2(0,i==2?-1:1))*stepUV;
            vec3 n=textureLod(a,p+d,0.).rgb;
            if(length(n-first)>.04 && length(n-textureLod(b,p+d,0.).rgb)<.018){
                result=vec4(value,1.);
                return;
            }
        }
    }
    best=min(stationary+.006,.17);
    vec3 camera=texture(scroll,p).xyz;
    // Bridge weak rows only if the bands above and below agree. Never
    // carry motion across a reversal or borrow it from a previous pair.
    if(camera.y<=.24 || camera.z<=.58){
        for(int i=1;i<=4;i++){
            vec2 d=vec2(0.,float(i)/float(textureSize(scroll,0).y));
            vec3 up=textureLod(scroll,p-d,0.).xyz;
            vec3 down=textureLod(scroll,p+d,0.).xyz;
            if(min(up.y,down.y)>.24 && min(up.z,down.z)>.58 &&
               abs(up.x-down.x)<=1. && up.x*down.x>0.){
                camera=(up+down)*.5;
                break;
            }
        }
    }
    if(camera.y>.24 && camera.z>.58){
        vec2 shift=vec2(camera.x*stepUV.x,0.);
        vec2 q=p-t*shift, r=q+shift;
        vec3 u=textureLod(a,q,0.).rgb, v=textureLod(b,r,0.).rgb;
        bool outsideA=q.x<0. || q.x>1.;
        bool outsideB=r.x<0. || r.x>1.;
        float error=length(u-v)+.35*patchError(q,r);
        // Preserve stationary overlays. Otherwise sample the SAME scroll
        // offset across edges, including strips visible in just one frame.
        vec4 local=texture(flow,p);
        bool follows=min(abs(local.x-camera.x),abs(local.z+camera.x))<1.1;
        if(stationary>.012 || error<.012 || (follows && error<.065)){
            if(outsideA || outsideB || error<.10 || error<stationary*.65 ||
               (follows && error<.22 && error<stationary)){
                result=vec4(outsideA ? v : (outsideB ? u : mix(u,v,t)),1.);
                return;
            }
        }
    }
    vec3 pan=texture(consensus,p).xyz;
    if(pan.z>.5 && dot(pan.xy,pan.xy)>.25){
        vec2 q=p-t*pan.xy*stepUV, r=q+pan.xy*stepUV;
        vec3 u=textureLod(a,q,0.).rgb, v=textureLod(b,r,0.).rgb;
        float err=length(u-v)+.55*patchError(q,r);
        // Preserve static overlays and prefer the coherent pan over
        // independent block guesses along high-contrast moving edges.
        if(best>.015 && err<best && err<.14){
            result=vec4(mix(u,v,t),1.);
            return;
        }
    }
    vec4 center=texture(flow,p);
    candidate(center.xy);
    candidate(-center.zw);
    for(int ring=1;ring<=3 && best>.006;ring++){
        for(int i=0;i<4;i++){
            vec2 dir = i<2 ? vec2(i==0 ? -1:1,0) : vec2(0,i==2 ? -1:1);
            vec4 n=textureLod(flow,p+dir*(8.*float(ring))*stepUV,0.);
            candidate(n.xy);
            candidate(-n.zw);
        }
    }
    result=vec4(value,1.);
}
"""


class Motion:
    def __init__(self, ctx, vertex):
        self.ctx = ctx
        self.fields = {}
        self.passes = []
        for shader in (SEARCH, WARP):
            program = ctx.program(vertex_shader=vertex, fragment_shader=shader)
            program["a"], program["b"] = 0, 1
            self.passes.append((program, ctx.vertex_array(program, [])))
        self.passes[1][0]["flow"] = 2
        self.passes[1][0]["consensus"] = 3
        vote = ctx.program(vertex_shader=vertex, fragment_shader=CONSENSUS)
        vote["field"] = 2
        self.vote = ctx.vertex_array(vote, [])
        scroll = ctx.program(vertex_shader=vertex, fragment_shader=SCROLL)
        scroll["field"] = 2
        self.scroll = ctx.vertex_array(scroll, [])
        self.passes[1][0]["scroll"] = 4

    def allocate(self, size, dtype):
        tex = self.ctx.texture(size, 4, dtype=dtype)
        tex.repeat_x = tex.repeat_y = False
        tex.filter = gpu.NEAREST, gpu.NEAREST
        return self.ctx.framebuffer([tex])

    def image(self, sid, pair, phase):
        new, old = pair
        if phase >= 1:
            return new
        if phase <= 0:
            return old
        if sid not in self.fields or self.fields[sid][1].size != new.size:
            if sid in self.fields:
                for target in self.fields[sid][:4]:
                    target.color_attachments[0].release()
                    target.release()
            grid = tuple((s+3)//4 for s in new.size)
            self.fields[sid] = [self.allocate(grid, "f2"), self.allocate(new.size, "f1"),
                                self.allocate(grid, "f2"), self.allocate((1, grid[1]), "f2"), None, None]
        field, image, consensus, scroll, previous, last_phase = self.fields[sid]
        if previous is new and last_phase == phase:
            return image.color_attachments[0]
        for index, tex in enumerate((old, new)):
            tex.filter = gpu.LINEAR, gpu.LINEAR
            tex.use(index)
        if previous is not new:
            field.use()
            self.passes[0][1].render(vertices=3)
            consensus.use()
            field.color_attachments[0].use(2)
            self.vote.render(vertices=3)
            scroll.use()
            self.scroll.render(vertices=3)
        image.use()
        field.color_attachments[0].use(2)
        consensus.color_attachments[0].use(3)
        scroll.color_attachments[0].use(4)
        program, vao = self.passes[1]
        program["t"] = phase
        vao.render(vertices=3)
        self.fields[sid][4:] = [new, phase]
        return image.color_attachments[0]

    def invalidate(self, sid):
        if sid in self.fields:
            self.fields[sid][4:] = [None, None]
